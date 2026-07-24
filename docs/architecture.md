# 架構

一個由 LLM 驅動的高自由度世界模擬引擎，建立在單一原則上：
**LLM 提案，引擎裁決。** 玩家與 NPC 都以自由文字表達任何
行動；LLM 把意圖轉成結構化的效果提案；一個確定性的核心
驗證並將其提交到只可追加的事件日誌。自由來自從不列舉
行動；一致性來自 LLM 永遠不直接改動狀態。

- [分層總覽](#分層總覽)
- [套件配置](#套件配置)
- [確定性核心 (`core/`)](#確定性核心-core)
- [解析管線 (`resolve/`)](#解析管線-resolve)
- [LLM 設定 (`llm/`)](#llm-設定-llm)
- [代理心智 (`agents/`)](#代理心智-agents)
- [引擎門面 (`api.py`)](#引擎門面-apipy)
- [IO 層 (`io/`)](#io-層-io)
- [一個行動的一生](#一個行動的一生)
- [時間模型](#時間模型)
- [測試策略](#測試策略)
- [不變式檢查表](#不變式檢查表)

## 分層總覽

```
                 ┌──────────────────────────────────────────┐
                 │  io/  — CLI frontend, YAML scenarios,    │
                 │         SQLite save (event log)          │
                 └───────────────────┬──────────────────────┘
                                     │ submit_intent / apply_effects
                 ┌───────────────────▼──────────────────────┐
                 │  api.py — GameEngine: publish, wake-ups, │
                 │  NPC scheduler, off-screen simulation    │
                 └───────┬──────────────────────┬───────────┘
        NPC/director     │                      │  every action
    ┌────────────────────▼───┐        ┌─────────▼────────────────┐
    │  agents/ — NpcMind,    │        │  resolve/ — pipeline:    │
    │  MemoryStore,          │  intent│  proposer → dry-run      │
    │  PerceptionService,    ├───────►│  validation → commit →   │
    │  Director              │        │  narrator                │
    └────────────────────────┘        └─────────┬────────────────┘
                 ┌──────────────────────────────▼──────────┐
                 │  llm/ — pydantic-ai agents, schemas,    │
                 │  prompts, Azure model tiers             │
                 └──────────────────────────────────────────┘
                 ┌──────────────────────────────────────────┐
                 │  core/ — WorldState, Effect algebra,     │
                 │  EventLog, SpaceGraph, Clock/Scheduler,  │
                 │  A* pathfinding.  ZERO LLM dependencies. │
                 └──────────────────────────────────────────┘
```

兩條硬性規則型塑了一切：

1. **單一改動路徑。** 唯一會改動世界狀態的程式碼是
   `WorldState.commit()`。LLM 輸出永遠只是一個*提案*，必須先通過
   驗證。
2. **事件日誌是唯一正典。** `WorldState` 是這個只可追加日誌的
   投影。存檔 = 日誌（SQLite）；載入 = 完整重播
   （`WorldState.replay`）。任何新效果都必須維持
   重播—快照相等性（`tests/test_replay.py`）。

## 套件配置

```
src/engine/
├── api.py            # GameEngine facade: publish, scheduling, wake-ups
├── core/             # deterministic kernel — no LLM imports
│   ├── entity.py     # Entity, Tile, kind constants, SYSTEM_ACTOR
│   ├── space.py      # Location, Landmark, Exit, SpaceGraph
│   ├── clock.py      # GameClock, Scheduler (min-heap wake-ups)
│   ├── effects.py    # the 9-effect discriminated union
│   ├── events.py     # Event, EventLog, JSON (de)serialization
│   ├── world.py      # WorldState: commit / fork / genesis / replay
│   └── pathfind.py   # A* on location grids
├── resolve/          # intent → validated events
│   ├── pipeline.py   # resolve(): proposer loop, dry-run plan, narrator
│   ├── guards.py     # the guard registry: one rule per function
│   ├── expand.py     # movement expansion; dispatches to the registry
│   └── view.py       # actor snapshot & recent-events rendering
├── llm/              # model plumbing
│   ├── models.py     # azure_model(tier) — large/medium/small
│   ├── prompts.py    # all instruction blocks (English)
│   └── schemas.py    # Proposal, PlannedStep, NpcDecision, verdicts
├── agents/           # minds above the pipeline
│   ├── npc.py        # NpcMind: perceive → decide → act loop
│   ├── memory.py     # MemoryStore: long-term / plans / episodic
│   ├── perception.py # PerceptionService: event routing & buffers
│   └── director.py   # Director: ambient narrative injection
├── gen/              # content generation — LLM proposes, validator adjudicates
│   ├── spec.py       # ScenarioSpec/EntitySpec output schema + spec→data/entity
│   ├── validate.py   # offline validators (no LLM/API key)
│   ├── generate.py   # generate→validate→retry loop; scenario/character agents
│   └── spawn.py      # runtime adapter: EntitySpec → CreateEntity + attach_npc
└── io/
    ├── cli.py        # terminal REPL frontend (+ /spawn command)
    ├── scenario.py   # YAML → Scenario; parse_scenario(dict) is the file-free half
    ├── generate.py   # CLI: python -m engine.io.generate "<brief>" → YAML
    └── persistence.py# SaveFile: SQLite append-only event log
```

## 確定性核心 (`core/`)

`core/` 有**零 LLM 依賴**——沒有 prompt、沒有 agent、沒有 IO。它被
直接單元測試，且永遠不需要 API key。

### 資料模型

**`Entity`**（`entity.py`）是通用物件：角色、物品與
道具全部都是 entity。

| 欄位 | 意義 |
|---|---|
| `id`, `kind`, `name`, `description`, `tags` | 身份（`kind` ∈ `character` / `item` / `prop`） |
| `props: dict[str, str\|int\|float\|bool]` | 所有可變狀態（hp、coins、`locked`、`dead`…） |
| `prop_meta: dict[str, str]` | 每個新奇 prop 鍵的一行意義（透過 `SetProp.description` 寫入），讓湧現狀態在其事件捲出脈絡後仍可解讀 |
| `location_id` + `tile` | 被放置於世界中，**或** |
| `container_id` | 位於另一個 entity 之內——兩者不可並存（放置互斥性） |

**Space**（`space.py`）是雙層模型，遊玩期間不可變：

- **語意層**——LLM 推理的對象：`Location`（名稱、
  描述）、具名 `Landmark`（錨定 tile + 描述）、具名 `Exit`
  （單向；此處的 `position` tile、彼處的 `arrival` tile）。
- **幾何層**——引擎管理的對象：每個 `Location` 是一個
  `width × height` 的 tile 網格加上一個 `blocked` 集合；`walkable()` =
  在界內 ∧ 未阻擋。`SpaceGraph` 持有所有 location。

Landmark 錨點經常是阻擋 tile（一口井、一張長桌）；A*
刻意尋路到最近的相鄰可行走 tile，而物品可以擺在阻擋 tile 上。

### 效果代數 (`effects.py`)

每個世界變動都是九種效果類型之一——一個封閉的、以 `type`
為判別依據的 Pydantic 判別聯集：

| 效果 | 欄位 | 套用語意 |
|---|---|---|
| `move_to` | entity, location, tile | 放置於 tile；清除包容關係 |
| `transfer` | entity, `to_container_id` 或 (location, tile) | 放入容器，或落地 |
| `set_prop` | entity, key, value | 設定一個 prop |
| `modify_num` | entity, key, delta, min/max | 帶夾限的數值加法變動；缺失的 prop = 0 |
| `transfer_num` | from, to, key, amount>0 | 數值 prop 的原子借記+貸記；由構造保證守恆，透支被拒 |
| `create_entity` | 完整 `Entity` | 具現化（可未放置） |
| `destroy` | entity | 移除；內容物散落到它原本所在之處 |
| `speak` | entity, utterance, `target_id?` | 純事件——無狀態變動，觀察者聽見 |
| `custom` | description, `entity_ids` | 代數無法表達之結果的逃生艙；本身無狀態變動 |

`custom` 僅承載敘事份量；機制上的後果必須搭配
`set_prop`/`modify_num`（例如：戰鬥 = 描述打擊的 `custom` +
`modify_num(hp, -N, minimum=0)`）。含有 custom 效果的步驟——或任何
被守衛標記為敏感的結構化效果（建立 entity、觸碰另一 entity 的
狀態、以無已知鑰匙解鎖、復活、銷毀未持有之物）——會
在管線中額外通過一次小模型審查，判定其合理性、*正當性*
（收益的來源、手段的持有、量級的合理）與*帳目*：描述或註記
宣稱、但沒有效果實際執行的任何狀態變動（`unbacked_claims`）都會
拒絕整個計畫——即「幽靈成功」守衛。

**受爭議的行為交由裁判，量級由引擎裁定。** 傷害或束縛另一個在場、
存活、未受束縛角色的步驟（負值 `modify_num`，或
`set_prop(immobilized/bound, true)`——確定性觸發，故友善行為
零成本）會在提交前由 contest agent 裁決。裁判只選**分級**（不出數字）：
`avoided`（機制代價被剝除，嘗試仍提交）、`grazed`（數值傷害減半、
束縛失敗）、`solid`（完整效果、束縛成立）。分級到倍率的映射
（`_CONTEST_MULTIPLIER`）由**引擎**持有，故量級不再由攻擊方措辭
決定——「LLM 出定性、確定性層算定量」的原則延伸到戰鬥。裁判的
註記取代步驟註記，使日誌陳述真實結果。這只是反射層級的裁定——
防守方經過考慮的回應發生在他自己被反應式喚醒的回合。無助的目標
（死亡、被束縛、不在場）不獲裁定：該行為直接落實。

在裁判之前，一道確定性的**量級守衛**先擋掉荒謬的數值：對他人某個
「受限量級」屬性（預設 `hp`）的單次負向 `modify_num`，若 `|delta|`
超過目標的滿值（`hp_max`，無則當前值）即被拒絕。因為它在 resolve
層、早於裁判，故對無助目標（跳過裁判）與活體目標（其代價再交裁判
縮放）一體適用，堵住「-999 必殺」措辭。

金錢與可計數物是在 entity 之間以 `transfer_num` 移動的數值
prop——守恆是結構性的（schema 在同一效果中借記付款者），而對
貨幣 prop 的裸正值 `modify_num` 會被守衛拒絕，不只是靠 prompt
勸阻。消耗品用盡時獲得 `destroy`（prompt 慣例）。

### 事件與日誌 (`events.py`)

一個 `Event` 是原子束：`seq`（嚴格遞增）、`game_time`、
`actor_id`、`effects`，加上原始的自由文字 `intent`、一則第三人稱
的事實性 `note`（供感知與敘事消費），以及一個 `location_id`
可見範圍（`None` = 全域，例如天氣）。`EventLog.append` 強制執行
seq 連續性；`event_to_json`/`event_from_json` 為持久化來回轉換。

### `WorldState` (`world.py`)

有狀態的投影：`space` + `prop_classes` + `clock` + `log` + `entities`。
`prop_classes`（`PropClasses`，`core/prop_classes.py`）是一張**宣告式的
prop 語意表**：某個 prop 鍵是貨幣（守恆）、終局（不可宣告，如 `dead`）、
束縛（`immobilized`/`bound`），還是受限量級（`hp` 及其滿值 `hp_max`）。
它把過去散在守衛層的模組常數與命名慣例收攏成單一世界設定，由引擎
預設加場景**加性**擴充（`extend()`，只能加寬、不能移除預設，故 LLM
無從鬆綁）。和 `space` 一樣是遊玩期不可變、隨 genesis/replay 傳入而
**不進 snapshot** 的設定——replay 等值性因此不受影響。

- **`commit(actor_id, effects, intent, note, location_id) → Event`**——
  單一改動路徑。先驗證*所有*效果（entity 存在、可行走性、
  包容環路檢查、數值 prop 檢查…）；任何問題都會拋出
  `ApplyError` 附上完整問題清單，且**不套用任何東西**。
  否則套用每個效果、蓋上 `Event` 戳記、追加到日誌。
- **批次檢查（`_validate_all` → `_batch_problems`）**——`validate_effect`
  逐一對「套用前」狀態判定，看不到同一 commit 內效果之間的衝突。
  批次層補上：同 commit 內對同一物品的多次 `Transfer`（give-then-drop
  的矛盾），以及同一 id 的多個 `CreateEntity`（否則後者靜默覆寫前者）
  都會被拒絕。移動會合法地對同一 entity 重複 `move_to`（A* 展開），
  故只約束 Transfer 與 CreateEntity。
- **`fork()`**——用過即棄的深拷貝（相同 space/clock、空日誌），
  用於在觸碰正典世界之前 dry-run 多步計畫。
- **`genesis(space, entities, start_time)`**——初始族群本身即事件
  #0（由 `$system` 進行 `create_entity` 批次），故僅憑日誌
  即可重建一切。
- **`replay(space, events, start_time)`**——藉由重新提交每個事件
  重建；確定性，由測試中的快照相等性驗證。
- 查詢：`entities_at()`、`contents()` 與 `resolved_position()`（沿
  容器鏈往上追到一個被放置的 entity）。`snapshot()` 為重播測試
  發出確定性 JSON。

### 時鐘與排程器 (`clock.py`)

`GameClock` 只會向前推進（`advance_to` 拒絕倒退）。
`Scheduler` 是一個以 actor id 為鍵的 `(game_time, tie, key)` 喚醒
最小堆；重新排程一個鍵會取代較舊的條目（過期的堆條目在
pop 時被跳過而非刪除）。這就是事件驅動時間模型的全部基礎——
沒有全域 tick。

### 尋路 (`pathfind.py`)

`astar(location, start, goal, extra_blocked)`——採曼哈頓啟發式的
四方向 A*。若目標 tile 本身被阻擋（landmark 錨點），它會
瞄準最近的相鄰可行走 tile。回傳含端點的 tile 路徑，若不可達
則回傳 `None`。`extra_blocked` 讓擴展階段能避開動態障礙而
不必重建 `Location`。

## 解析管線 (`resolve/`)

`resolve/pipeline.py: resolve(actor_id, intent)` 把自由文字轉成
已提交的事件。**玩家與 NPC 共用這條路徑**——引擎中任何地方
都沒有玩家專屬分支。

```
intent ──► render view + recent events (view.py)
       ──► proposer agent ──► Proposal = ordered [PlannedStep]
       ──► _plan(): dry-run on world.fork()
       │      per step: expand_effects() guards ──reject──┐
       │                custom plausibility + claims audit ──reject──┤
       │                contest referee (hostile acts) ─ adjudicates │
       │                fork.commit() (ApplyError) ──reject──┤
       │                                                    │
       │   any rejection: whole plan discarded, problems ───┘
       │   fed back to the proposer (up to 3 total attempts)
       ──► all steps pass → commit each step to the REAL world
       ──► narrator renders 1–3 second-person sentences from summary notes
```

關鍵性質：

- **全有或全無的計畫。** 一個 `Proposal` 是有序的
  `PlannedStep` 清單（effects + `summary_note` + `duration_minutes`）。fork
  在步驟之間串接狀態，使後面的步驟看得見前面的；任何失敗的
  步驟都會拒絕*整個*計畫。正典日誌永遠不會見到局部計畫。
- **拒絕就是修正訊號。** 問題（附清楚的英文原因）會被追加到
  下一次 proposer prompt 的 `[Previous proposal rejected]` 之下。
  格式錯誤的輸出（`UnexpectedModelBehavior` / `ValidationError`——
  例如即時模型的 `{"move_to": {...}}` 形狀）會被轉成同樣可重試的
  拒絕，而非崩潰。
- **守衛是確定性的，prompt 只降低頻率。** 所有硬性規則都存在於
  守衛註冊表（`guards.py`）／管線中，而非 prompt 文字。

### 確定性守衛 (`guards.py` + `expand.py`)

規則層是一個**註冊表**（`resolve/guards.py`）：每條規則一個
函式，用 `@guard(...)` 依效果類型註冊，在效果進入移動擴展前
依序執行。守衛可以放行、附原因拒絕、改寫效果、把步驟標記為
待合理性審查，或*了結*它（確定性地正當——後面的守衛與審查
都跳過）。加一道防線 = 加一個註冊函式，永遠不必擴張 match
陳述。**註冊順序即執行順序**（了結會中斷後續守衛），所以量級
守衛註冊在「觸碰他人數值」守衛之前，才不會被後者的了結跳過。
`expand_effects(world, actor_id, effects)` 接著做純粹的
機制部分，回傳 effects + problems +
`review_reasons`：

守衛判定「某個 prop 是不是貨幣／終局／束縛／受限量級」時，不再
讀模組級常數，而是查 `world.prop_classes`（見
[確定性核心](#確定性核心-core)的 PropClasses）——這讓一個場景宣告的
`gems` 貨幣或 `sanity` 量級能被每一道守衛看見。這張表是不可變的
世界設定（隨 `space` 一起傳給 genesis/replay），LLM 永遠不能藉
重新分類某個 prop 來鬆綁守衛。

- **行動者健全性**——存在、未死亡、確實被放置於某處
  （`expand.py`）。
- **移動擴展**（`expand.py`）——單一提案的 `move_to`
  會變成完整的 A* tile 路徑；跨 location 的移動經由出口路由
  （走到出口位置、穿越、走到到達側的目標）。目的地被另一個
  角色佔據 → 在前一 tile 停下。
- **轉移守衛**——從另一個*存活*角色身上拿取會被拒絕
  （需經互動取得其同意；屍體像任何容器一樣可搜）；從上鎖容器
  拿取會被拒絕（先解鎖）；拾取/放入會自動把行動者走到物品/容器
  處；放下預設為行動者當前 tile。把一件物品移入它*已經*所在的
  容器（無操作重送）會被 `world.validate_effect` 拒絕——這封住
  了「幽靈麥酒」：同一杯酒被反覆「端上」而狀態未動；續一杯是
  `create_entity` 新物品，不是再轉移同一杯。
- **束縛守衛**——設有 `immobilized`/`bound` 的行動者不能
  自行移動、轉移物品或移動金錢（說話與 custom 掙扎仍可
  運作）；view 對他人顯示 `bound` 旗標。束縛某人 =
  `custom` + `set_prop(target, "immobilized", true)`；解放 =
  設為 false。
- **說話守衛**——*只是*舞台指示的話語
  （`(nods)`、`*waves*`、`（點頭）`）會被拒絕（說話+手勢混合
  則允許）；幽靈 `target_id` 會被靜默丟棄（對空氣說話）；
  對不在場或死亡目標說話會被拒絕。
- **Custom 守衛**——`entity_ids` 中提到的每個角色都必須
  同處一地，否則步驟被拒絕。
- **可及守衛**——對無法解析到行動者所在 location 的 entity
  進行 `set_prop`/`modify_num`/`destroy`/`transfer_num` 會被拒絕
  （不能從另一個房間解鎖強箱）。
- **鑰匙守衛**——`set_prop(locked, false)`：若容器的 `key_id`
  prop 指名一個鑰匙 entity，行動者必須（可傳遞地）持有它——
  持有它會以零 LLM 成本了結解鎖，缺少它則是拒絕；
  沒有已知鑰匙的鎖改送合理性審查。
- **守恆守衛**——對貨幣 prop（`world.prop_classes.currency`：
  預設 `coins`、`gold`、`gems`… + 場景宣告）的正值
  `modify_num` 一律拒絕：金錢經由
  `transfer_num` 移動。從一個存活角色身上*拿走*金錢會被拒絕
  （同意，如同物品）；從屍體或已解鎖容器則是一次伸手取物；
  上鎖容器封鎖之。
- **量級守衛**——對他人某個受限量級 prop（`prop_classes.capped`，
  預設 `hp`）的單次負向 `modify_num`，若 `|delta|` 超過目標滿值
  （`hp_max`，無則退回當前值）即被拒絕；拒因要求「陳述企圖、
  代價交裁決」。它在 contest 裁判之前執行，故對無助目標與活體
  目標一體適用——堵住提案方以「必殺」措辭夾帶 `-999`。自傷、
  治療（正 delta）、非角色目標、非受限 prop 皆豁免。逐效果守衛
  看不到同步驟的兄弟效果，故 `expand.py` 另跑一道**跨效果聚合**
  （`magnitude_batch_problem`）：把同一步驟中對同一（目標、prop）
  的負向 delta 加總，超過滿值同樣拒絕——封住「拆成兩個 -20」的
  繞道。
- **死亡守衛**——對另一角色的 `set_prop(dead, true)` 會被
  拒絕：死亡是引擎的傷亡規則，永遠不是一項宣告。
  復活（`dead` → false）被標記為待審查。
- **銷毀守衛**——角色永遠不能被 `destroy`；消耗你所持有之物
  是免費的；銷毀其他任何東西都被標記為待審查。
- **敏感性旗標**——`create_entity`，以及觸碰另一 entity 的
  `set_prop`/正值 `modify_num`，即使沒有 `custom` 也會把步驟
  標記為待合理性審查（敵意的數值代價改為了結給 contest 裁判，
  故戰鬥不會被雙重計費）。

### View 渲染 (`view.py`)

`render_actor_view()` 為 proposer 與 NPC 心智建立行動者的世界
快照：遊戲時間、自身、location + 所站 tile、landmark、出口、
同處的 entity 及其 id/旗標、自己的物品欄、自己的狀態 prop。
**容器可見性規則**存在於此：已解鎖的非角色容器內嵌列出
內容物；上鎖容器隱藏之；角色的物品欄一律私密（看不進口袋）。
數值 prop 以 float 儲存（`modify_num`/`transfer_num` 的算術），
但 `fmt_prop_value()` 讓整數值顯示為 `coins=14` 而非 `14.0`——
玩家與送進 LLM 的快照皆然。角色的 `pronouns` prop（若有）會
一併呈現，讓敘事與 note 一致地稱呼該角色。

`render_recent_events(limit=6)` 渲染行動者所在 location 上最近的
可觀察事件（note + 引號說話）——**取自事件日誌**，而非會在
別處被抽乾/消費的感知緩衝。這正是多回合對話得以連貫的原因。

## LLM 設定 (`llm/`)

- **`models.py`**——`azure_model(tier)` 從 `.env`
  （`AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY`，各層的部署經由
  `AZURE_DEPLOYMENT_{LARGE,MEDIUM,SMALL}`）在 `AzureProvider` 之上
  建立一個 pydantic-ai `OpenAIChatModel`。三層：**large**（director、
  關鍵場景）、**medium**（proposer；預設後備）、**small**
  （合理性審查、例行 NPC tick）。
- **`schemas.py`**——結構化輸出：`Proposal` / `PlannedStep`、
  `PlausibilityVerdict`（`allowed` + `reason` + `unbacked_claims`）、
  `ContestVerdict`（`outcome: avoided|grazed|solid` 分級 + 替代 `note` +
  `reason`；裁判選檔位、引擎算數字）、`NpcDecision`（`intent`、
  `new_memories: [MemoryWrite]`、可選 `plans`、`wake_in_minutes`）。
- **`prompts.py`**——所有指令，皆為英文：
  - `PROPOSER_INSTRUCTIONS`——效果使用慣例（單一 `move_to`、
    金錢經由 `transfer_num`、解鎖需持有鑰匙、`speak` 中不含舞台
    指示、最小化的忠實效果、永不提案死亡…）
    以及如何回應拒絕。
  - `NARRATOR_INSTRUCTIONS`——1–3 句第二人稱句子，只複述
    summary note，永不杜撰事實或其他角色的反應。
  - `NPC_DECISION_INSTRUCTIONS`——每回合一個第一人稱意圖、無刺激時
    遵循計畫、被搭話時確實回答、對威脅做出反應、
    記憶重要性量表。
  - `PLAUSIBILITY_INSTRUCTIONS`——兩項判斷：合理性與正當性
    （拒絕物理違規／憑空變出／影響不在場者，並
    檢查收益來源、手段持有、量級合理；
    允許合理的創意）以及帳目稽核（列出
    宣稱但無效果支撐的狀態變動；嘗試本身不需支撐）。
  - `CONTEST_INSTRUCTIONS`——敵意行為的裁判：衡量知覺、
    狀況與情境；不知情/無助的防守方全額承受（`solid`）；
    只選檔位（`avoided`/`grazed`/`solid`）不出數字，量級由引擎
    倍率決定；以真實結果改寫日誌 note。僅為反射裁定。
  - `DIRECTOR_INSTRUCTIONS`——環境事件注入規則（見下文）。

註：這個 pydantic-ai 版本使用 `Agent(retries=N)`；沒有
`output_retries`。

## 代理心智 (`agents/`)

### PerceptionService (`perception.py`)

訂閱每一個已發布的事件。把可觀察的行
（`[MM-DD HH:MM] note`、`X said: "…"`）路由到每個角色的字串
緩衝：全域事件給所有人，location 事件給同處角色，永遠不給
行動者自己（你*記得*自己的行動，你不*觀察*它們）。
它也追蹤每個角色最後已知的 location，並在跨 location 移動時於
起點合成「`X left for Y.`」的行。
**`drain(actor_id)` 具消費性**——讀一次即清空緩衝；`peek()`
僅供診斷用。

### NpcMind (`npc.py`)

一個 `take_turn(engine) → minutes` 週期：

1. **感知**——`perception.drain()` + `render_actor_view()`。
2. **回想**——以觀察（或 view）作為檢索查詢，
   `MemoryStore.render(query)`。
3. **決策**——一次 LLM 呼叫 → `NpcDecision`。
4. **記憶**——寫入 `new_memories`，若有提供則替換計畫。
5. **行動**——`engine.submit_intent(npc_id, decision.intent,
   advance_clock=False)`——與玩家*相同*的管線。失敗本身
   也會被記住（「我試著…但失敗了（…）」）。
6. 回傳 `duration + wake_in_minutes` 作為下次喚醒延遲。

若 NPC 曾離場（設有 `offscreen_since`），下一回合會注入一則
閒置間隔備忘（「你如常過著日子…」）而非假裝沒有時間流逝。

### MemoryStore (`memory.py`)

三層：

| 層 | 內容 | 來源 |
|---|---|---|
| `long_term` | 常存知識、價值觀、目標 | scenario YAML `mind.long_term` 種子 |
| `short_term` | 當前計畫 | YAML `mind.plans`，由 NPC 決策替換 |
| `episodic` | 帶重要性 1–10 的日期化經驗 | 每回合寫入 |

情節檢索評分 `recency (0.98^hours) + importance/10 +
2 × relevance`，其中 relevance 是字元二元組（bigram）Jaccard
相似度——無需 tokenizer，故對中文也適用，日後可換成嵌入
向量。晉升/壓縮（episodic → long-term）已保留但尚未
實作。*沒有* `mind:` 種子的 NPC 會行為失常（一個真實觀察到的
故障模式）——務必為 scenario NPC 播種。

### Director (`director.py`)

一個節奏 agent，每經過 `every_minutes`（預設 120）遊戲時間排程
一次。每次掃描它讀取最近約 15 則事件 note 並決定
（`DirectorCall.inject`）是否經由 `engine.commit_world_event()`
注入**一個環境敘事事件**（天氣、遠處聲響）——一個無效果的純
note 事件。它從不控制角色，也從不改動 entity 狀態。

## 引擎門面 (`api.py`)

`GameEngine(world, agents, save=None, player_id=None)` 串接一切：

- **`submit_intent(actor_id, intent, advance_clock=True)`**——正典的
  行動路徑。執行解析管線、發布每個已提交事件，
  然後將時鐘推進 `max(1, duration_minutes)`（僅玩家；NPC
  回合傳入 `advance_clock=False`）。
- **`apply_effects()` / `set_prop()` / `modify_num()` /
  `commit_world_event()`**——供前端、腳本與 scenario 邏輯使用的
  非 LLM 改動介面。它們仍會提交**並發布**，故
  感知、喚醒、死亡規則與存檔都會看見。永遠不要
  直接呼叫 `world.commit()`——它會繞過發布。
- **`_publish(event)`**——追加到 `SaveFile`、扇出給訂閱者
  （一律包含 `perception.on_event`），然後 `_wake_listeners(event)`。
- **`attach_npc(mind)` / `attach_director(director)`**——註冊並
  排程首回合。

### 反應式喚醒 (`_wake_listeners`)

沒有這一層時，NPC 的閒置計時器會讓他們無視問候與竊盜
（兩者都是真實的 bug）。顯著事件會把受影響角色的下一回合
拉前到*現在*：

| 觸發 | 誰被喚醒 |
|---|---|
| 定向說話 | 目標 |
| 未定向說話、`custom` 行為、`transfer`（竊盜/交遞）、`transfer_num`（金錢易手）、致傷的 `modify_num` / `destroy`、`create_entity`（有人/物入場） | 涉及的主體**以及**所有同處旁觀者（目擊） |
| 跨 location 離開 | 留在起點的每個人（追擊決策） |

`create_entity` 列入目擊，故執行期 `/spawn` 或 Director 引入的新角色會驚動
在場者（genesis 例外——它無 `location_id`，被目擊守衛的 location 判斷擋掉）。

房間內移動與靜默 `set_prop` *不*顯著，永遠不會驚動整個
房間。行動者永遠不會喚醒自己；死亡的 NPC 被跳過。
*玩家造成的*反應式喚醒會被標記（`_reactive_wakes`）並在那一回合
豁免於離場跳過——一個綁進單一計畫的偷了就跑，不能只因
竊賊已離開就把目擊者降級為排程模式。NPC 造成的喚醒不獲
豁免：否則兩個離場的 NPC 閒聊會每回合互相重新武裝對方的
旗標，永遠燒 LLM 預算。

### `catch_up_npcs(max_turns=8, max_turns_per_npc=1)`

從排程器彈出到期的喚醒，直到沒有剩餘或達到上限。兩道上限
防止反應式喚醒淹沒玩家（NPC 回合不推進時鐘，故同處 NPC 會在
同一凍結瞬間互相重新武裝）：`max_turns=8` 是全域後盾；
`max_turns_per_npc=1` 限制單一 NPC 每次 catch-up 至多一回合——
圍捕仍會成形（不同 NPC 各反應一次），但沒人會在零遊戲時間內
為同一杯酒道謝四次。被上限擋下的 NPC，其多餘的喚醒延後一分鐘
到下一次 catch-up。特殊鍵：director 掃描。對每個到期的 NPC：

- **在場**（與玩家同一 location）或**被反應式喚醒**：執行
  `take_turn()`（LLM 呼叫），依其回傳的延遲重新排程。
- **離場**（且非反應式）：**無 LLM 呼叫**——`mark_offscreen()`、
  重新排程 +60 分。這是成本閥；NPC 在再次相遇時一次性
  補上（閒置間隔備忘）。

NPC 行動永遠不推進全域時鐘——它們活在玩家行動所消耗的
時間「之內」。

## IO 層 (`io/`)

### 持久化 (`persistence.py`)

`SaveFile` = 一張 SQLite 表：`events(seq INTEGER PRIMARY KEY, body TEXT)`。
存檔檔案**即是**事件日誌——沒有快照。`append(event)` /
`load_events()`；載入時以 `WorldState.replay()` 重建世界。

### 情境 (`scenario.py`)

YAML → `Scenario(name, space, entities, start_time, player_id, npc_seeds,
prop_classes)`。Schema：`name`、`start_time`、`locations`（size、blocked
tiles、帶錨點的 landmark、帶 `to`/`position`/`arrival` 的 exit），
`entities`（kind、tags——恰好一個 entity 必須帶 `player` tag——、
location/tile 或 `container`、props，NPC 則含一個 `mind:` 區塊 →
`NpcSeed(long_term, plans)`），以及可選的頂層 `prop_classes:` 區塊
（`currency`/`restraint`/`terminal` 清單 + `capped` 映射）加性擴充引擎
預設的 prop 語意表。呼叫端經由 `WorldState.genesis()` 把 entity 清單
轉成 genesis 事件，並把 `prop_classes` 一併傳入。`load_scenario(path)`
只是薄殼，主體是不碰檔案系統的 `parse_scenario(data: dict,
default_name)`——生成器的離線驗證器與執行期路徑都直接餵 dict 進來，
不落地成檔。

隨附情境：**demo.yaml**（森林戰鬥、巡邏 NPC、死亡）、
**tavern.yaml**（多 NPC 群戲、以 coins-as-props 交易、竊盜偵測）、
**manor.yaml**（容器探索、鑰匙/鎖不對稱、守衛 NPC）、
**dockyard.yaml**（夜間走私：三個播種 NPC、一個上鎖強箱 + 鑰匙、
賄款、潛行/社交/目擊動態）。

### CLI (`cli.py`)

薄 REPL：補上 NPC → 印出 `render_actor_view` + 抽乾的感知 →
讀取輸入 → 斜線指令或 `submit_intent` → 補上 NPC → 抽乾 →
檢查玩家 `dead`。斜線指令：`/look`、`/props <id>`、
`/set <id> <key> <value>`（經由 `engine.set_prop` 路由，故是真實
事件）、`/spawn <brief>`（於玩家所在地執行期生成一個新角色並
入場，見 `gen/`）、`/quit`。失敗只顯示敘事——給模型看的
`result.problems` 是內部修正訊號，不外洩給玩家。入口：
`uv run python -m engine.io.cli scenarios/demo.yaml [--save saves/x.db]`。
在 Windows 上，用腳本驅動引擎時請設定 `PYTHONIOENCODING=utf-8`。

## 一個行動的一生

玩家輸入「buy an ale from the barkeep」：

1. `cli.py` → `engine.submit_intent(player_id, text)`。
2. `pipeline.resolve()` 渲染酒館 view + 最近 6 則日誌事件；
   proposer 回傳一個計畫，例如步驟 1：對 Gorm `speak`；步驟 2：
   `transfer_num(player → gorm, coins, 2)` + `transfer(ale → player)`。
3. `_plan()` 在 fork 上 dry-run 兩個步驟——`expand.py` 檢查 Gorm 在場
   且存活、必要時把玩家走到吧檯、確認麥酒不在上鎖容器內；
   fork 在步驟之間串接狀態。一個壞步驟（比方說幽靈 `ale_2`）
   會拒絕整個計畫，proposer 附原因重試。
4. 每個已驗證的步驟提交到真實世界；`_publish` 把兩個事件
   追加到 SQLite、為房間另一頭的 Old Tobb 緩衝可觀察行，
   並由 `_wake_listeners` 把 Gorm 的回合拉前（定向說話 + 物品
   轉移）。
5. narrator 依 summary note 寫出 1–3 句第二人稱句子。
6. 時鐘按計畫的持續時間推進；`catch_up_npcs()` 執行——Gorm
   （被喚醒、在場）進行一個完整的 LLM 回合並回覆；他的回覆
   和任何其他一樣是一個 `submit_intent`。

## 時間模型

- **事件驅動，無全域 tick。** 世界沉睡直到下一次排定的喚醒；
  時鐘跳躍，從不滴答。
- 只有玩家行動推進時鐘；NPC 反應發生在那個時間切片「之內」。
- 反應式喚醒（如上）覆蓋閒置排程；`max_turns=8` 全域上限與
  `max_turns_per_npc=1` 每-NPC 上限一起框住每次補進的爆發
  （後者防止同處 NPC 在零時間內互刷重複對白）；離場排程框住
  LLM 成本。

## 內容生成 (`gen/`)

場景與角色由生成器產出，而非手寫 YAML。它把引擎的核心哲學
——**LLM 只提案，確定性層裁決**——延伸到內容產線：LLM 產出
一份 spec，離線驗證器判定，任何問題原封回饋給下一次嘗試。
`gen/` 刻意與檔案 I/O 和 CLI 解耦（為將來的執行期動態生成鋪路）。

- **`spec.py`**——`ScenarioSpec`/`EntitySpec` 家族是 LLM 的結構化
  輸出 schema，鏡像 YAML 形狀，唯一偏差是 `locations`/`landmarks`/
  `exits` 用帶 id 的 list（結構化輸出對固定欄位 list 遠比動態 key
  dict 可靠）。可選的 `PropClassSpec`（`ScenarioSpec.prop_classes`）讓
  生成器宣告非預設貨幣／束縛／量級——例如把 heist 的自訂通貨標成
  currency 使其守恆。`spec_to_data()` 轉回 `parse_scenario` 吃的 dict
  （並帶出 `prop_classes`，空則省略），`spec_to_entity()` 轉成引擎
  `Entity`。
- **`validate.py`**——離線驗證器（無 LLM、無 I/O、無 API key）。
  `validate_scenario(data)` 是靜態全場景檢查：`prop_classes` 形狀
  （清單／映射型別，`_prop_classes_problems`）、往返 `parse_scenario`
  + `genesis`、幾何（size、界內、exit 對接、blocked）、實體
  （placement XOR、可走性、container 環、`key_id`/`pronouns`、
  重複 id、角色不得裝容器）、A* 可達性（沒人被牆困住、所有 location
  從玩家起點可達）。`validate_new_entity(spec, world)` 是執行期對
  活世界的把關（id 衝突、tile 被佔、角色須 placed 且有 mind）。
  錯誤字串具體指名肇事物件，原封當作模型的修復訊號。
- **`generate.py`**——通用「生成→驗證→帶錯誤重試」迴圈
  （仿 `resolve/pipeline.py`），捕 `UnexpectedModelBehavior`/
  `ValidationError` 轉為可重試問題；`generate_scenario`、
  `generate_character`;耗盡預算則 `GenerationFailed`。
- **`spawn.py`**——執行期 adapter：`spawn_npc(engine, spec, agent)`
  把 spec 轉成 `CreateEntity` 走 `engine.apply_effects()`（commit +
  publish，故感知/喚醒/存檔全都看見），再把 `mind` 建成 `NpcSeed`
  → `NpcMind` 掛上 `attach_npc`。這是未來 Director 於劇情高點引入
  角色會走的同一條純函式路徑。

兩個入口：CLI 場景生成器
`uv run python -m engine.io.generate "<brief>"` → `scenarios/<name>.yaml`
（`io/generate.py` 只是 argparse + 寫檔的薄殼）；遊戲內 `/spawn <brief>`
於執行期生成角色並入場。**執行期動態地圖尚未做**——`SpaceGraph`
只在 genesis 建立，新增地點需新 effect 走 commit/replay 並保持
replay 等值性，屬未來獨立工作；`LocationSpec` + `validate_location` +
重試迴圈屆時可直接重用。

## 測試策略

| 層 | 方法 |
|---|---|
| `core/` | 純單元測試（`test_world`、`test_replay`、`test_clock`、`test_pathfind`）——零 LLM |
| pipeline | `test_pipeline.py` 中的 `make_agents()` + `proposer_stub()`：一個依序重播罐頭提案的 `FunctionModel`（接受單步 dict 或 `{"steps": [...]}`） |
| NPC 心智 | 以 `TestModel(custom_output_args=...)` 給固定的 `NpcDecision`（`test_agents`） |
| director / 離場 | `test_director_offscreen.py` |
| scenario + 存檔 | `test_scenario_persistence.py`（YAML 載入、存/載來回） |
| 生成 / 驗證 | `test_gen_validate.py`（隨附場景全通過 + 每條檢查一個壞例）、`test_generate.py`（`FunctionModel` 跑重試迴圈 + 往返載入）、`test_spawn.py`（執行期入場、感知、replay 等值性） |
| playtest 回歸 | `test_fixes.py`（親手試玩發現的 bug 各釘一條確定性測試） |
| 即時模型 | 僅手動驗收——將腳本化的意圖序列送入 `submit_intent()`（絕不手動遊玩），通常委派給下述開發子代理；歷史見 `docs/playtest_report.md` |

### 開發子代理

三個 Claude Code 子代理分工開發流程（都不修改引擎程式碼，
修正一律落在主執行緒）。兩個遊玩型代理共用
`docs/playtest_harness.md` 作為 harness 的唯一事實來源
（驅動模式、環境、記錄要求、accepted-by-design 清單、
歷史 bug watch-list——新 bug 類別加在那裡，不加在代理定義檔）：

- **player**——以數種遊玩風格對即時模型自適應地遊玩一個
  scenario，回傳體驗回饋 + 症狀清單（不做根因分析）。
- **playtester**——QA/診斷：對即時模型執行固定意圖序列、
  擷取逐字稿、把異常根因追到 file:line。
- **reviewer**——phase commit 前的唯讀審查：以不變式檢查表
  審 diff，回報 file:line 發現與 ready/needs-changes 判定。

新內容的典型鏈：`engine.io.generate` → player → 在主執行緒
修正 → playtester 做回歸測試 → reviewer → commit。

共用 fixture 在 `tests/conftest.py`（森林 + 城堡 + 英雄 + 劍）。
部分 fixture 資料刻意使用中文以測試非 ASCII 處理。
測試套件永遠不需要 API key。

## 不變式檢查表

修改引擎時，保持這些為真：

1. 所有改動都經由 `WorldState.commit()`；LLM 輸出永遠只是
   一個提案。
2. 重播相等性：`replay(log).snapshot() == live.snapshot()`
   （`tests/test_replay.py`）。
3. 守衛是守衛註冊表（`resolve/guards.py`）／管線中的確定性
   程式碼；prompt 只降低誤行為頻率。新守衛在註冊表中註冊，
   絕不作為零散的 if。
4. 計畫是原子的——一個失敗的步驟拒絕整個提案；
   正典日誌永遠不記錄局部計畫。
5. 前端/腳本改動使用 `GameEngine.apply_effects()`（或其包裝），
   絕不直接 `world.commit()`，使發布/感知/喚醒/存檔保持
   一致。
6. 新的 agent 呼叫必須把 `UnexpectedModelBehavior`/`ValidationError`
   轉成可重試的拒絕，而非崩潰。
7. `perception.drain()` 具消費性；供 prompt 使用的對話脈絡取自
   事件日誌（`render_recent_events`），而非緩衝。
8. 放置互斥性：一個 entity 有 (location, tile) *或* 一個容器，
   絕不兩者兼有；無包容環路。
9. 資源守恆：貨幣/可計數 prop（`world.prop_classes.currency`）只經由
   `transfer_num` 在 entity 之間移動；對貨幣 prop 的裸正值 `modify_num`
   會被拒絕，而其他敏感的結構化效果（建立、觸碰另一 entity 的狀態、
   無鑰匙解鎖）至少要通過合理性審查。prop 語意（貨幣／終局／束縛／
   受限量級）由 `PropClasses` 這張不可變世界設定決定，只由引擎預設
   加場景加性擴充，LLM 不可鬆綁。
9b. 量級由裁決層決定，不由攻擊方措辭：對他人受限量級 prop 的單次
   負向 `modify_num` 不得超過其滿值（量級守衛），而落地傷害 =
   contest 檔位 × 提案代價（引擎持有倍率表）。
10. commit 批次守恆（`world._batch_problems`）：單一 commit 內不得
    把物品重送給它現有的持有者（無操作幽靈轉移）、不得對同一
    物品重複 `Transfer`、不得重複同一 id 的 `CreateEntity`。
11. 內容生成沿用同一分工：生成器輸出 spec，`gen/validate.py`
    離線裁決；驗證失敗帶著具體錯誤重試，絕不寫入未經驗證的內容。
    生成/入場的角色一律 placed（不裝進容器）並帶 `mind`。
