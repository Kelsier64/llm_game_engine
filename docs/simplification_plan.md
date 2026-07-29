# 簡化計畫

一份針對現行架構的收斂清單。來源是對 `docs/architecture.md` 的通讀
（2026-07-29），**尚未對照程式碼驗證**——標記 `待確認` 的項目要先讀碼
確認問題確實存在，再決定是否動手。

前提判斷：這個架構在**結構上**站得住。九種效果、單一 commit 路徑、
日誌即正典、守衛註冊表，每一層職責清楚，而且多數守衛背後都有一個
實際發生過的 bug——這種由事故長出來的複雜度刪掉就會讓 bug 回來。
真正肥的是**單一回合的 LLM 呼叫次數**，以及幾處重構做到一半留下的
重複。

排序依「值得做的程度」（收益 ÷ 風險），不是依難度。

- [1. 審查改為計畫層級，且排在確定性檢查之後](#1-審查改為計畫層級且排在確定性檢查之後)
- [2. 砍掉 Director，三層模型降為兩層](#2-砍掉-director三層模型降為兩層)
- [3. review 與 contest 合併為單一步驟裁決](#3-review-與-contest-合併為單一步驟裁決)
- [4. 收掉 `projection.py` 的第二份可見 prop 白名單](#4-收掉-projectionpy-的第二份可見-prop-白名單)
- [5. Discord 與 Web 的 session 抽共用](#5-discord-與-web-的-session-抽共用)
- [6. 刪除死欄位](#6-刪除死欄位)
- [不要動的地方](#不要動的地方)
- [結構性觀察：只加不減](#結構性觀察只加不減)

---

## 1. 審查改為計畫層級，且排在確定性檢查之後

**優先度：高。收益最大，語意風險最低。**

### 現狀

`resolve/pipeline.py: _plan()` 逐步驟推進：對每個 `PlannedStep` 跑守衛 →
敏感就送小模型合理性審查 → 敵意就送 contest 裁判 → `fork.commit()` →
下一步。

### 問題

1. **付了錢才發現不用付。** 計畫是全有或全無的：第 4 步撞到確定性守衛，
   整個計畫作廢，但前 3 步的審查呼叫已經付掉了。proposer 最多重試 3 次，
   這個浪費會被乘上去。
2. **審查被切碎，判斷變弱。** 架構文件自己指出，審查是整條管線裡唯一
   同時看得到原始 intent、步驟 note 與實際效果的一層。但 **intent 本來
   就是計畫層級的東西**——`drink from my mug of ale` 卻 commit
   `destroy(purse)` 這種 `unasked_effects`，本質上要看整份計畫才判得準。
   逐步驟切開等於把這一層唯一的優勢削掉一半。

### 改法

把確定性與 LLM 判斷分成兩相：

- **第一相（純確定性）**——整份計畫在 `world.fork()` 上跑完：守衛註冊表、
  `expand_effects`、`magnitude_batch_problem`、`fork.commit()`。逐步驟串接
  狀態的性質不變（後面的步驟仍看得見前面的）。任一步失敗即整份作廢，
  **一次 LLM 都沒付**。
- **第二相（LLM 判斷）**——第一相全過後，把第一相收集到的
  `review_reasons` 連同原始 intent、全部步驟的 note 與效果，**一次呼叫**
  審完整份計畫。

審查只回答 accept/reject，不改動 fork 狀態，所以搬到最後不影響任何
既有語意。contest 裁判會改寫步驟 note，需要留在第一相之後、真實提交
之前（見第 3 項）。

### 影響範圍

`resolve/pipeline.py` 的 `_plan()`；`llm/schemas.py` 的
`PlausibilityVerdict`（改為承載計畫層級結果，`unbacked_claims` /
`unasked_effects` 需能指出是哪一步）；`llm/prompts.py` 的
`PLAUSIBILITY_INSTRUCTIONS`（輸入從單步變成整份計畫）。

### 風險

- 審查 prompt 的輸入變長，小模型在長 context 下的判斷品質要實測。
- 回饋粒度看似變粗，但**實際上沒有損失**：計畫本來就是原子的，拒絕一步
  等於拒絕全部，回饋訊息仍可指名步驟序號。

### 驗收

- 既有 pipeline 測試全綠（`tests/test_pipeline.py`、`test_fixes.py`）。
- 新增一條測試：一個「前面步驟敏感、後面步驟撞確定性守衛」的計畫，
  斷言審查 agent **零呼叫**。
- 由 playtester 跑一次 `docs/playtest_harness.md` 的既有意圖序列，
  特別確認 A 類缺口（destroy 目標與意圖不符）仍被擋下——這項改動理應
  讓它擋得**更**準，不能變差。

---

## 2. 砍掉 Director，三層模型降為兩層

**優先度：高。純刪除，風險低。**

### 現狀

`agents/director.py` 每經過 `every_minutes`（預設 120）遊戲時間排程一次
掃描，讀最近約 15 則事件 note，決定是否經由 `commit_world_event()` 注入
**一個無效果的純 note 事件**（天氣、遠處聲響）。它使用 **large** 模型層。

### 問題

CP 值是整個系統最低的一塊：一個 agent、一份 prompt、`catch_up_npcs` 裡
一個排程器特殊鍵、一個測試檔（`test_director_offscreen.py`），換來的是
偶爾一句環境敘述。而且引擎裡**最不關鍵的工作配了最貴的模型**。

順著看，`llm/models.py` 的 large 層另一個宣稱用途「關鍵場景」在架構文件
裡沒有具體落點（`待確認`：可能根本沒接線）。

### 改法

兩個選項，建議 A：

- **A（建議）：整個拿掉。** 刪 `agents/director.py`、`DIRECTOR_INSTRUCTIONS`、
  `GameEngine.attach_director` 與 `catch_up_npcs` 的 director 特殊鍵、
  三個前端 `build_engine` 裡的掛載。`commit_world_event()` **保留**——它是
  給腳本與場景邏輯的通用介面，不專屬 Director。
- **B（保守）：留著但降到 small 層**，只拿掉模型分層的浪費。

無論 A 或 B，先確認 large 層是否還有其他使用者；若無，`azure_model(tier)`
收成 medium + small 兩層，少一個設定軸、少一個 `AZURE_DEPLOYMENT_*`
環境變數、少一條分支。

### 影響範圍

`agents/director.py`、`llm/prompts.py`、`llm/models.py`、`api.py`、
`io/cli.py: build_engine`、`tests/test_director_offscreen.py`
（離場測試要保留，拆出 director 部分）。

### 風險

選 A 就是刪功能——若日後要做「劇情高點引入角色」，`gen/spawn.py` 的
`spawn_npc()` 已經是那條純函式路徑，不依賴 Director 存在。

---

## 3. review 與 contest 合併為單一步驟裁決

**優先度：中。做完第 1 項後再評估。**

### 現狀

兩者都是小模型對一個步驟的判斷。管線已做過一次防重複計費：敵意的數值
代價由守衛「了結」交給 contest 裁判，所以純戰鬥步驟不會被雙重計費。

### 問題

但**帶 `custom` 的敵意步驟仍然兩次都付**——而戰鬥步驟幾乎都帶 custom
（架構文件的慣例就是「描述打擊的 `custom` + `modify_num(hp, -N)`」）。
也就是說，最常見的戰鬥步驟正好落在雙重付費上。

### 改法

合併成單一「步驟裁決」呼叫，輸出 schema 擴充為
`allowed` + `reason` + `unbacked_claims` + `unasked_effects` +
**可選** `contest_outcome`（`avoided|grazed|solid`）+ 替代 `note`。
檔位到倍率的映射（`_CONTEST_MULTIPLIER`）仍留在引擎——「LLM 出定性、
確定性層算定量」這條不能動。

### 風險

**這是本清單裡風險最高的一項。** 一個 prompt 同時做合理性審查、雙向
帳目稽核與敵意裁決，很可能三件都做糊。而且第 1 項完成後，審查已經
變成每計畫一次，這裡的節省幅度會小很多——**先做第 1 項，再重新量
這項還值不值得**。

---

## 4. 收掉 `projection.py` 的第二份可見 prop 白名單

**優先度：中。`待確認`——可能只是文件沒跟上。**

### 現狀（依文件）

架構文件的可見性一節寫「可見性規則只有一份，住在 `resolve/visibility.py`」，
`visible_props()` 讀的是**計算出來**的 `prop_classes.visible`。

但同一份文件的 Web 一節描述 `projection.py` 時仍寫著「規則刻意鏡射
view.py」「非玩家實體只揭露一小張 prop 白名單（`_VISIBLE_PROPS`）」。

### 問題

如果 `_VISIBLE_PROPS` 這個模組級常數真的還在，那就是重構做了一半：一份
算出來的白名單旁邊擺一份手寫的，正是當初那次漂移的**完全相同形狀**
（守衛讀 `prop_classes.restraint`，旗標卻寫死 `immobilized`/`bound`）。
場景宣告一個自訂束縛 prop 時，文字視圖看得見、2D 畫面看不見。

### 改法

1. 先讀 `io/web/projection.py`，確認 `_VISIBLE_PROPS` 是否仍存在且仍被使用。
2. 若在：刪掉，改呼叫 `resolve/visibility.py: visible_props()`。
3. 若不在：修正 `docs/architecture.md` 的 Web 一節敘述（文件與程式碼不符
   時以程式碼為準，然後修文件——見 `CLAUDE.md`）。

### 驗收

`tests/test_projection.py` 需有一條測試：場景宣告一個自訂 restraint prop，
斷言它同時出現在 `render_actor_view()` 文字與 `project_*()` 結構投影中。
這條測試同時釘住不變式 13。

---

## 5. Discord 與 Web 的 session 抽共用

**優先度：中低。純收斂，無語意風險。**

### 現狀

架構文件直接寫明「`WebSession` 對應 Discord 的 `GameSession`」。兩邊各自
實作：一局一個引擎、一個 `asyncio.Lock` 序列化回合、同一套回合編排
（`submit_intent` → `catch_up_npcs` → `perception.drain` → 檢查死亡）。

### 改法

抽出共用 session core（引擎持有、turn lock、回合編排），兩個前端只留
transport 差異：Web 多「事件扇出給多個 socket」與「重連用 scrollback」，
Discord 多「embed 與按鈕組裝」。

### 注意

不變式 14 必須跟著搬進共用層：**訂閱回呼自行吞掉所有例外**，
`WebSession.on_event` 是範本。抽共用時最容易漏掉的就是這個 try/except。

---

## 6. 刪除死欄位

**優先度：低。順手做。**

`io/web/projection.py` 以 `getattr(loc, "theme", None)` /
`getattr(lm, "sprite", None)` 讀取，但 `core/space.py` 的 `Location` /
`Landmark` 沒有這兩個欄位，場景 YAML 也無從宣告——**永遠是 `None`**。
這不是向前相容，是假的向前相容。要嘛把欄位補進 space 模型 + scenario
schema + `gen/spec.py`，要嘛刪掉。建議刪；真的要主題化再一次做完整條路徑。

⚠️ entity 上的 `sprite` **prop** 是真的（在 `prop_classes.visible` 裡，
會送到客戶端），不要一起刪。

---

## 不要動的地方

這些看起來像重複或過度設計，但是本質複雜度：

- **`move_to` 與 `transfer` 的重疊。** 兩者都能把 entity 放到
  `(location, tile)`，看似可合併成單一 `place(entity, dest)`。**不行**——
  移動會被 A* 展開成對同一 entity 的多次 `move_to`，這正是
  `world._batch_problems` 只約束 `Transfer` 與 `CreateEntity`、放過
  `move_to` 的原因。合併後這條批次規則會變得很難表達。這是**負載中的
  重複**。
- **兩道 NPC 上限**（`max_turns=8` 全域 + `max_turns_per_npc=1` 每 NPC）。
  每 NPC 那道生效後，全域那道只在超過 8 個 NPC 同處時才咬得到，看似冗餘。
  但它是幾行的後盾，且防的是不同的失效模式，留著。
- **九種效果代數、守衛註冊表、fork dry-run、事件日誌即正典、前端零權威。**
  這些是這個引擎能成立的原因。

---

## 結構性觀察：只加不減

比任何單一層更值得注意的是**這個專案面對新問題的預設解法**：再加一道
判斷。

- destroy 目標對不上 → 加 `unasked_effects` 稽核
- 量級被措辭綁架 → 加量級守衛，再加跨效果聚合守衛，再加 contest 裁判
- 可見性漂移 → 抽出 `visibility.py`（這次是收斂，好例子）

每一道單看都合理，但這條路徑**沒有回收機制**——`docs/architecture.md`
與 `docs/playtest_report.md` 裡沒有任何一筆記載「某道守衛因為被新的一道
涵蓋而被移除」。

建議加進 `CLAUDE.md` 的工作慣例：

> 每加一道守衛或審查，順手問一句「有沒有哪道舊的現在是它的子集」。

以第 1 項為例——審查改成計畫層級之後，某些逐步驟的敏感性旗標可能就
沒有單獨存在的必要了。
