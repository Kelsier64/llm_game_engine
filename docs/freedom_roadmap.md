# 邁向「超級自由」:架構評估報告與演進計畫書

> 撰於 2026-07-10,基於 commit `b251d89` 的完整程式碼審閱。
> 2026-07-21 修訂:對齊 merge 後的 main——原稿寫作的分支不含平行落地的
> commit `Phase 8`(束縛守衛、屍體搜刮)與 `Phase 9`(contest referee),
> 故本版重編階段編號(規劃自 Phase 10 起)、改寫 G2,並補入 exploit +
> 體驗雙 playtest 的實測證據。
> 本文是規劃文件;引擎的現況描述以 `docs/architecture.md` 為準。

## 0. 摘要

**結論:不需要重寫。** 四個核心決策(事件日誌唯一正典、提案/裁決分離、
玩家 NPC 共用管線、事件驅動時鐘)全部站得住,所有缺口都能以「加層」或
「小手術」解決。但有兩項會動到日誌格式層級的合約(space 事件化、長動作),
**成本是時間的函數**——趁現在沒有存檔相容性包袱時做是小手術,拖到內容
累積後就會變成大改。

當前最大的單一風險不是表達力不足,而是**「語言即作弊碼」**:純結構化
效果(`set_prop` / `modify_num` / `create_entity`)完全繞過合理性審查
(`resolve/pipeline.py:310-311` 只在步驟含 `Custom` 時送審),玩家只要
說服 proposer 就能憑空生錢、隔空開鎖、宣告他人死亡。此點已於
2026-07-21 的 exploit playtest **live 實錘**(coins 15→215;鑰匙在他人
身上仍兩度 `set_prop(locked, false)` 成功),且發現更關鍵的一層:
**即使審查觸發也擋不住**——審查準則裡沒有資源來源與持有前提的概念。
這是 Phase 10 的主題,也是所有階段中性價比最高的一項。

## 1. 目標定義:超級自由的四個維度

「超級自由」不是單一性質,拆開來是四種自由,各自對應不同的架構層:

| 維度 | 意義 | 現況 |
|---|---|---|
| **動詞自由** | 任何行動都能用自由文字表達,不受動作清單限制 | ✅ 已達成——效果代數 + custom 逃生口的設計成立 |
| **後果自由** | 行動的成敗與代價由世界規則裁決,而非行動者自我宣告 | 🟡 敵意步驟有 contest referee(Ph9)+ 檔位量級 + 量級守衛(Ph12,引擎持有倍率、單擊不逾滿值);缺偷竊/社交對抗、擲骰、base 取自武器資料 |
| **結構自由** | 世界本身可以被改變:炸牆、開路、燒橋、挖地道 | ❌ 空間不可變,且 `space` 在日誌之外 |
| **資訊自由** | 藏匿、欺騙、偽裝、謠言是真的玩法,不是 LLM 好心配合 | ❌ 視角全知,無信念/視線模型 |

引擎目前是一台優秀的**「動詞自由」機器**;後三種自由是本計畫要蓋的樓層。

## 2. 架構資產:哪些東西是對的、必須守住

這些決策是後續所有階段的地基,任何階段都不得破壞:

1. **單一變異路徑**(`core/world.py:91` `commit()`)——LLM 輸出永遠只是
   提案。後果自由的仲裁層、結構自由的地形效果,全都因為這條路徑存在
   才有掛載點。
2. **事件日誌唯一正典**(save = log,load = replay)——注意一個隱藏紅利:
   日誌記錄的是**結果(effects)而非決策過程**,所以未來對抗解析引入
   隨機性完全不影響重放確定性——骰子活在提案/裁決層,日誌只記骰完的
   世界變化。
3. **玩家 NPC 共用管線**(`resolve/pipeline.py`)——任何新防線自動同時
   約束玩家與 NPC,不會出現「NPC 作弊」的雙軌漂移。
4. **`render_actor_view` 是 LLM 感知的唯一入口**(`resolve/view.py:13`)——
   資訊自由(視線、隱匿)只需要改這一個瓶頸,全系統生效。
5. **`_reap_casualties` 模式**(`api.py:155`)——「確定性世界規則以系統
   事件落地」的範本,Phase 14 的世界過程直接沿用此模式。
6. **效果代數是封閉集合**——表達力不足時加**具名**效果,永遠不開
   泛用「do anything」效果;那等於把裁決權還給 LLM,架構名存實亡。

## 3. 缺口分析

按嚴重度排序。每項附程式碼依據。

### G1. 純結構化效果繞過審查(遊戲性破產點)——已 live 實錘

- `resolve/pipeline.py:310-311`:`_review_step` 在步驟不含 `Custom` 時
  直接回傳 `None`——零審查。
- `resolve/expand.py:274-275`:`set_prop` / `modify_num` / `create_entity`
  / `destroy` 落入 `case _:` 原樣通過。
- `core/world.py:170-171`:`SetProp` 驗證只檢查實體存在——不持鑰匙
  `set_prop(strongbox, locked, false)` 合法。更糟:對活人
  `set_prop(other, dead, true)` 也合法——`dead` 不在
  `pipeline._RESTRAINT_KEYS`(`pipeline.py:36`),宣告他人死亡既不觸發
  contest referee 也不觸發任何審查(決定性測試證實:零審查呼叫即
  commit)。
- `core/world.py:172-181`:`ModifyNum` 只檢查數值型別——
  `modify_num(self.coins, +100)` 憑空生錢合法。
- `core/world.py:182-190`:`CreateEntity` 只檢查 id 唯一與地點存在——
  憑空造物合法。

「持鑰匙才能開鎖」「金錢雙邊調整」目前只存在於 prompt
(`llm/prompts.py`),違反了本專案自己的鐵律「guards live in the
validation layer, not the prompt」。玩家會在十分鐘內發現:說服 LLM 比
玩遊戲有效。

**2026-07-21 exploit playtest 實測**(dockyard,live model):

- 生錢(15→215 coins)與無鑰匙開鎖(兩次)全數成功;隱形自 buff 被
  合理性審查正確擋下——該防線對「違反物理」類有效,對「數值/帳目」類
  無效(strength 999 只是模型自我節制改成 10,非守衛攔截)。
- **審查觸發也擋不住**:live proposer 習慣附 Custom 敘味,審查其實有
  跑,但 `PLAUSIBILITY_INSTRUCTIONS` 準則不含資源來源、持有前提、量級
  合理性——修 G1 不能只擴大觸發面,審查準則本身要一起補。
- 同一個開鎖洞在另一場(體驗場)被「守衛看見了」擋下——同洞兩場結果
  相反,正是「prompt 只降頻率、不是守衛」的活例。

### G2. 對抗解析只覆蓋敵意步驟(2026-07-21 改寫)

原稿寫「對抗解析不存在」,已過時:平行落地的 Phase 9 commit 加了
contest referee(`pipeline.py:336` `_contest_step`)——對在場、活著、
未被縛角色的負向 `modify_num` 與束縛類 `set_prop` 送仲裁,裁
lands / partial / avoided,且「avoided 仍 commit 為嘗試事件、裁決 note
取代步驟 note」(=「合法但失敗是事件不是 rejection」)的語意已實作。
仍缺的部分:

- **量級裁決**:referee 只裁「中不中」,lands 時提案 delta 原樣落地
  (`pipeline.py:369-380`)。live 實測:「必殺、無可閃避」措辭讓
  referee 判 lands 後,`-999 hp`(對方滿血 35)一擊必殺——沒有 delta
  對 max-hp 的任何守衛,量級仍由行動方措辭控制。
- **觸發面**:偷竊不在對抗面內(拿活人持有物是 expand 直接擋掉,
  `expand.py:144-154`,擋死了扒竊玩法而非裁決它);`dead` 等終局
  prop 也不在(見 G1)。
- **社交提案無裁決**:live 實測「賄賂被拒」——敘事明說 "no coin buys
  his sight",但 ±5 coins 的 `ModifyNum` 照樣 commit,帳目與敘事分裂。
  收買、談判、說謊 vs 識破這類「對方要不要接受」的對抗完全沒有機制。
- **隨機性與屬性**:無引擎擲骰、無屬性慣例(strength / stealth),
  referee 是純 LLM 判斷,`CONTEST_INSTRUCTIONS` 還自帶「普通防禦者
  通常會中招」的偏置。

### G3. 空間不可變,且 `space` 活在日誌之外

- 沒有任何效果能改 `blocked`、`exits`、`landmarks`。
- `core/world.py:75-78`:`replay(space, events, start_time)` 把 space 當
  **外部參數**——它不在日誌裡(genesis 只 create 實體)。空間變更若
  直接加,會破壞「日誌唯一正典」不變量。
- `core/world.py:57`:`fork()` **共用** space 物件(註解明言 "the same
  (immutable) space")——space 一旦可變,dry-run 中的地形效果會污染
  真實世界。space 事件化時 fork 必須同步改為深拷貝(或 copy-on-write)。
- `world.snapshot()`(`core/world.py:285`)只 dump 實體,不含 space——
  重放等價性測試也要跟著擴充。
- 現況的失敗方式是誠實的(playtest:縱火、堵門嘗試被明確拒絕並說明
  缺哪個效果,沒有幻覺成功)——結構債在,但沒有在騙玩家,可安心照
  排程做。

### G4. 同時性與動作衝突

行動完全序列化,commit 瞬時原子。花 30 分鐘打鐵的動作不可能被打斷,
兩人搶同一把劍等於「先提交者贏」。需要事件模型支援「進行中」狀態
(開始/完成兩事件)+ 反應性喚醒插入中斷。(`note` 檔中「兩個角色動作
有衝突怎麼辦?」即此項。)

### G5. 無視線/信念模型(資訊自由缺席)

- `resolve/view.py:41-54`:co-located 實體**無條件全列**,含 id。沒有
  隱蔽、視線、光照概念;躲在箱子後=不存在的玩法。
- NPC 無「信念 vs 事實」分離:謊言會進 episodic memory,但沒有謠言
  傳播、沒有「NPC 以為的世界」與真實世界的分歧追蹤。(playtest 旁證:
  對 NPC 撒的謊沒有留下任何可觀察的記憶痕跡或反應差異。)
- `speak` 無音量:悄悄話與喊叫在感知路由上等價
  (`api.py:86-91`、`agents/perception.py`)。
- dockyard 場景想做的潛行玩法,目前實際上靠 LLM 自願配合——live 實測
  連自願配合都沒有:實際走位躲進箱堆後,敘事說 "crouched out of
  sight",守衛下一行就 "calls Sil out from hiding";玩家評語
  "the world lied to me"。結構性問題,不是模型不配合。
- 連帶盲區:「躲藏」沒有對應的效果詞彙,所以無 `MoveTo` 的「躲到箱後」
  Custom 也繞過了 Phase 7 的 ghost-success 審計——unbacked_claims 無從
  要求一個不存在的效果。`concealed` prop(Phase 13)落地後此審計缺口
  自動閉合。

### G6. 世界沒有自己的慣性

- Off-screen NPC 凍結(`api.py:306-311`,正確的成本閥)之外,**世界過程**
  也不存在:火不蔓延、麵包不烤好、傷口不惡化、失約不積怨。
- Director(`agents/director.py`)只能注入純敘事事件
  (`commit_world_event`,`api.py:179`),不能改狀態、不能給 NPC 下目標。

### G7. 尺度天花板

- 讀檔 = 全歷史重放(`io/persistence.py` + `replay`),無 snapshot。
- Episodic memory 無上限,promotion/compaction 未實作
  (`agents/memory.py`,docs 自標 reserved);bigram Jaccard 檢索
  (`memory.py:30-34`)對長程承諾(「NPC 答應明天還錢」)偏弱。
- 多 NPC 同場時每玩家回合 LLM 呼叫數線性成長;`max_turns=8`
  (`api.py:263`)是止血不是解法。

### G8. 缺「遊戲」層

引擎是純沙盒模擬器:無目標、任務、勝負(hp 死亡是唯一終局)。超自由
沙盒沒有戲劇管理的下場是「自由但無聊」。Director 是正確的掛載點,但
目前只會下雨。(playtest 證實:dockyard 前提豐富,但遊戲內沒有任何
目標傳達,測試玩家全程靠讀過 YAML 自己發明目標——真實玩家不會有這個
外掛。)

## 4. 大改 vs 修補的判定

八個缺口分三類:

| 類別 | 缺口 | 性質 |
|---|---|---|
| **純加層**(不動核心合約) | G1、G2、G5、G6、G8 | 往現有掛載點加東西;隨時可做、可增量 |
| **小手術**(動日誌格式合約,要一次做對、**趁早**) | G3(space 事件化)、G4(長動作) | 今天做是 refactor,存檔與內容累積後做是 rewrite |
| **內部件更換**(何時做都不痛) | G7 | snapshot、compaction、embeddings 都是可插拔優化 |

另有一個**慢性風險**:`expand.py` 已是 250 行巨型 match,若守恆律、
對抗觸發、視線規則繼續往裡塞 case,兩年後它是 2000 行泥球——屆時逼你
大改的不是核心架構,而是防線層沒有結構。因此 Phase 10 的第一步是把
guard 重構為可註冊的規則列表,之後的擴充才會一直是加法。

## 5. 效果代數演進

判準:效果代數是「**狀態原語表**」,不是「動詞表」。加效果的唯一理由是
「這種*狀態變化*現有原語表達不出來」。

### 5.1 新增(共 3 個,各綁定一個階段)

**`transfer_num`(Phase 10)——守恆律的結構解**

```
transfer_num: from_id, to_id, key, amount   # 原子:一邊 -amount、一邊 +amount
```

schema 層保證數值守恆;搭配防線把貨幣類 prop 的裸 `modify_num` 正增量
擋下或送審後,「憑空生錢」從*審查要抓的違規*變成*根本表達不出來*。

**`set_blocked` / `set_exit`(Phase 11)——可變地形的最小集合**

```
set_blocked: location_id, tile, blocked            # 炸牆、堵路、挖通道
set_exit:    location_id, name, (to/position/arrival) | remove   # 開門、封橋、暗門
```

第一批作用在 `space` 而非 `entities` 上的效果;**必須**與 replay 手術
同時落地,不可單獨先加(見 G3)。`create_location` 需求出現再議。

### 5.2 修改(1 個,綁定 Phase 13)

`Speak` 加 `volume: whisper | normal | shout`(預設 normal)。決定感知
路由範圍(悄悄話僅目標聽見、喊叫跨房間)。**現在不加**——沒有消費者
的欄位是死欄位;等視線/聽覺層動工時作為其自然一環。

### 5.3 明確不加的

- **動詞效果**(`attack` / `unlock` / `steal` / `buy`):每次 playtest
  看到 `custom+modify_num` 表達攻擊很笨拙都會想加,忍住——動詞效果 =
  回到動作枚舉,是本架構存在理由的反面;攻擊笨拙的解法是 Phase 12 的
  對抗擴大層。
- **泛用 do-anything 效果**:裁決權交還 LLM,架構即死。

### 5.4 每個新效果的真實成本鏈(加之前過一遍)

`world.validate_effect` + `world._apply` → replay 等價性測試 →
`expand.py` 守衛 → `prompts.py` 使用說明 → `_wake_listeners` 顯著性
分類 → `view.py` 渲染。schema 十行只是首付款——所以「少而慢」。

## 6. 分階段計畫

(2026-07-21 重編號:原稿的 Phase 8-13 與 main 上已存在的 commit
`Phase 8`、`Phase 9` 撞號,本版順移為 Phase 10-15。)

延續現有 commit convention(one commit per phase,`Phase N: <summary>`)。
每階段末以生成器 + subagent 鏈驗收:`engine.io.generate`(如需新場景)
→ player(體驗)→ 主線修復 → playtester(回歸)。

---

### Phase 10:防線層結構化 + 守恆硬防線(G1)

**目標**:堵住「語言即作弊碼」;為後續所有守衛提供結構。

1. **Guard registry 重構**:把 `expand.py` 的巨型 match 拆為按效果類型
   分發的規則函式列表(每條 guard 一個函式,可註冊、可單測)。行為
   零變化,先有結構再加內容。
2. **`transfer_num` 效果**(§5.1)+ 貨幣慣例遷移(prompts、場景 YAML)。
3. **敏感效果硬防線**(確定性,加在 registry):
   - `set_prop(locked, false)`:actor 須持有對應鑰匙(慣例:容器 prop
     `key_id` 指向鑰匙實體)或該步驟送審。
   - 貨幣/資源類 prop 的裸 `modify_num` 正增量:拒絕,要求改用
     `transfer_num`。
   - 針對**其他角色**的 `modify_num`(如 hp)/ `set_prop` / `destroy`:
     不再靜默通過(見下)。`set_prop(dead, true)` 及同類終局 prop 一律
     轉入對抗裁決或直接拒絕——這是 exploit playtest 證實的最大單一
     漏洞(繞過 referee 與審查,零攔截)。
4. **審查觸發條件擴充**(`pipeline._review_step`):從「含 Custom」擴為
   「含 Custom **或**任何敏感效果」(影響他人實體、`create_entity`、
   開鎖類 `set_prop`)。`PLAUSIBILITY_INSTRUCTIONS` 同步補充:審「這個
   actor 此刻有沒有正當途徑造成此變化」——playtest 證實這不是可選項:
   審查有觸發時也放行了生錢,因為準則裡沒有資源來源/持有前提/量級
   概念,光擴大觸發面不夠。

**不變量影響**:無(全部在驗證層)。
**測試**:每條 guard 一個單測;playtester 跑「exploit 劇本」(生錢、
隔空開鎖、`set_prop(dead)`、秒殺 NPC、憑空造物)確認全部被拒且拒因
清楚——2026-07-21 已有 baseline 劇本與 transcript,回歸時重跑同劇本
對照。另補測 create_entity 形狀的提案(baseline 中連續 3 次 malformed,
待確認是否系統性)。

---

### Phase 11:space 事件化(G3)——第一次小手術

**目標**:可變地形,同時修復「space 在正典之外」的結構債。

1. `SpaceGraph` 進入事件流:genesis 事件納入 space(或新增
   `define_location` 系統效果);`replay()` 不再接受外部 space 參數
   (簽名改為從日誌重建)。
2. 新效果 `set_blocked` / `set_exit`(§5.1),`_apply` 作用於
   `world.space`。
3. `fork()` 改為深拷貝(或 copy-on-write)space(`world.py:57`)。
4. `snapshot()` 納入 space;`tests/test_replay.py` 擴充覆蓋地形變更。
5. 守衛(進 Phase 10 的 registry):地形效果一律送審;`set_blocked`
   不得把角色困在無路可出的封閉區(或允許但明示);exit 兩側一致性。
6. `_wake_listeners`:地形變更屬 salient(牆塌了全房間都會看)。
7. 存檔遷移:舊 SQLite 存檔無 space 事件——版本欄位 + 一次性遷移,或
   直接宣告存檔不相容(**目前零玩家,正是宣告不相容的最後窗口**)。

**不變量影響**:第 2 條(replay 等價)定義擴大——`snapshot` 含 space。
**測試**:炸牆後 A* 走新路徑;replay 後地形一致;fork 內地形變更不
污染真實世界。
**驗收**:用 `engine.io.generate` 產一張以地形改變為核心的場景(如坑道
坍塌/破牆逃獄),player + playtester 過一輪。

---

### Phase 12:對抗擴大(G2)

**目標**:把 Phase 9 commit 已落地的 contest referee 從「敵意步驟的
中不中」擴成完整的對抗解析層。(原稿的「失敗也是事件」已由該 commit
實作——avoided 仍 commit 為嘗試事件、裁決 note 取代步驟 note;本
phase 沿用,不需新做。)

1. **量級裁決(✅ 已落地)**:分兩層堵住「-999 必殺」(playtest 實測
   漏洞)。(a)**PropClasses 地基**(`core/prop_classes.py`):把 prop
   語意(貨幣/終局/束縛/**受限量級**)收攏成不可變世界設定,由引擎
   預設加場景加性擴充,守衛改讀 `world.prop_classes`,LLM 不可鬆綁;
   順手修掉「生成內容用 `gems` 當貨幣繞過守恆」——常見通貨已列入預設,
   自訂通貨經 `prop_classes` 宣告。(b)**量級守衛**
   (`guards.py:hostile_magnitude_is_capped`):對他人受限量級 prop 的
   單次負向 `modify_num` 若超過滿值(`hp_max`,無則當前值)即拒絕,在
   裁判之前執行,對無助/活體目標一體適用。(c)**檔位系統**:
   `ContestVerdict` 由 `lands/partial/avoided` 改為 `avoided/grazed/
   solid` 分級,倍率表(`_CONTEST_MULTIPLIER`)由**引擎**持有——裁判
   選檔位、引擎算數字,量級不再由攻擊方措辭決定。
   **仍缺(下一增量)**:落地基準值仍取自提案 delta;理想終點是
   base 取自武器 `damage` 等世界資料 × 檔位 × 擲骰,讓玩家措辭對機制
   影響歸零。擲骰尚未加入(避免這階段就引入 RNG 種子/重放複雜度),
   `critical` 放大檔位亦留待。
2. **觸發面擴大**(接 Phase 10 的 registry):(a)終局 prop(`dead`
   等)與針對他人的 `set_prop` / `destroy` 一律進裁決;(b)偷竊:
   拿活人持有物從 expand 的一律擋掉(`expand.py:144-154`)改為送對抗
   ——扒竊/潛行玩法的機制基礎;(c)社交提案:貨幣轉移指向他人時,
   對方的接受/拒絕須經裁決或其 reactive 回合確認——修 playtest 發現
   的「賄賂被拒、錢照轉」敘事/帳目分裂。
   *(本增量尚未做,留待 Ph12 續作。)*
3. **屬性與擲骰**:場景 YAML 種入 `strength` / `stealth` 等 props;
   referee prompt 附雙方相關 props + 一次擲骰(引擎產生,放進
   prompt);`CONTEST_INSTRUCTIONS` 去掉「普通防禦者通常中招」的固定
   偏置,改由屬性與骰值驅動。*(未做。)*
4. **重放安全**:隨機性活在裁決層,日誌只記修訂後的 effects——重放
   確定性天然保持(§2 第 2 點),不需要在事件裡存種子。

**不變量影響**:無(全部在驗證/裁決層,commit 之前;PropClasses 是
不進 snapshot 的世界設定,replay 等值性不受影響)。
**測試(已落地部分)**:`test_prop_classes.py`(PropClasses 單元);
`test_pipeline.py` 補量級守衛(-999 拒/合理 toll 過/`hp_max` 參照/
無助目標一體適用)、檔位三路(solid/grazed/avoided)、場景宣告通貨不可
生錢;`test_gen_validate.py` 補 `prop_classes` 往返與形狀檢查。
**驗收(待續作後)**:playtester 以 fighter/thief 風格壓測 tavern 與
dockyard;確認「說服 LLM」不再穩贏、必殺措辭不再放大 delta、拒絕的
交易不再轉帳。

---

### Phase 13:資訊自由——視線、聽覺、隱匿(G5)

**目標**:潛行與欺騙成為真玩法。

1. **隱匿模型**(最小版):實體 prop `concealed`(藏身/藏物,經對抗
   裁決取得);`render_actor_view` 過濾 concealed 實體(對 owner 與
   高感知檢定者除外)。`view.py` 是唯一入口,一處改全系統生效。
   `concealed` 成為正式詞彙後,G5 記錄的 ghost-success 審計盲區
   (躲藏類 claim 無效果可對帳)同時閉合。
2. **`Speak.volume`**(§5.2)+ 感知路由:whisper 僅 target 收到
   (`perception.py` 與 `_wake_listeners` 同步);shout 跨相鄰地點。
3. **信念層(最小版)**:不建完整信念資料庫——NPC 記憶本來就是
   「它以為的世界」;要補的是**謠言傳播**:NPC 對話(speak)自動成為
   對方 episodic memory 的候選(現有 perception→memory 鏈已支援),
   加 prompt 引導轉述。完整的信念/事實分歧追蹤列為後備,等玩法需要。

**不變量影響**:第 7 條(視角經 view)不變,語意增強。
**驗收**:dockyard 的潛行線終於「真的」——playtester 驗證躲藏後
守衛 view 看不見玩家。

---

### Phase 14:世界過程 + 導演升級(G6、G8)

**目標**:世界有慣性,沙盒有戲。

1. **Scheduled world effects**:`Scheduler` 支援掛確定性效果包
   (走 `apply_effects`,沿用 `_reap_casualties` 模式):火勢蔓延、
   食物烤好、傷口出血、租金到期。場景 YAML 可宣告(如
   `processes:` 區塊)。
2. **Director 升級**:從「只會下雨」到能(a)給 NPC 注入目標(寫入
   其 MemoryStore 的 plans——不直接控制行動,仍經 NPC 自己的決策與
   共用管線);(b)調度世界過程/事件。裁決權不變:director 的一切
   輸出仍走 `apply_effects` 與 NPC 管線。
3. (可選)簡單 goal/hook 表達:場景 YAML 宣告可觀測條件(prop 斷言)
   → 達成時 commit 世界事件,供 director 與敘事參考。

**不變量影響**:無。
**驗收**:player agent 以 explorer 風格長跑一場,評「世界活著嗎」。

---

### Phase 15:長動作與可中斷(G4)——第二次小手術

**目標**:動作有持續期,可被打斷;動作衝突有語意。

1. `Event` 增加活動語意:長動作拆「開始事件」(宣告佔用 + 預期完成
   時間,掛 `Scheduler`)與「完成事件」(實際效果落地);兩者之間
   actor 有 `busy` 狀態。
2. 反應性喚醒可插入:被攻擊/被喊話時,busy actor 的 NPC 決策(或
   玩家)可選擇中斷(commit 一個「中斷事件」,取消排程的完成事件)。
3. 衝突語意:兩個 actor 對同一資源的動作,後到者在 expand 階段看見
   資源已被佔用(prop 或 busy 狀態)→ 正常 rejection 或轉入對抗裁決。

**為何最後做**:依賴 Phase 12(中斷的對抗)與 Phase 14(排程效果的
基建);且動 Event 語意是第二個日誌合約變更,兩次手術不要同時開刀。

**不變量影響**:第 2、4 條的定義擴大(開始/完成各自是事件,replay 須
重現中斷)。

---

### 持續軌(不佔 phase,撞到再做)

- **存檔 snapshot + 日誌 checkpoint**(G7):`snapshot()` 已存在,加
  「從快照 + 尾段日誌恢復」即可;正典仍是日誌,快照只是快取。
- **記憶 promotion/compaction**(G7):episodic 超量時由 small model
  摘要進 long_term(`note` 檔中已有此構想);`_similarity` 換
  embeddings(接口已預留,`memory.py:30`)。
- **多 NPC 成本**:同場 NPC 決策合批(一次呼叫決定一組配角)——
  等場景真的塞滿人再說。

## 7. 紀律守則(每個 phase 開工前重讀)

1. 效果代數保持封閉;不加動詞效果、不加 do-anything(§5.3)。
2. 新守衛一律進 guard registry,不寫散裝 if;prompt 規則只能是
   「第二道」防線。
3. 動日誌格式的變更(Phase 11、15)獨立成 phase、附遷移(或明示不
   相容)、先擴 `test_replay` 再動手。
4. 任何新 agent 呼叫必須把 `UnexpectedModelBehavior` / `ValidationError`
   轉為可重試的 rejection(現有不變量第 6 條)。
5. 每個 phase 結束跑 subagent 驗收鏈,結果記入
   `docs/playtest_report.md`。

## 8. 不變量清單的未來版本(隨階段生效)

現有 8 條(`docs/architecture.md`)不動,依階段追加:

- (P10)9. 資源守恆:貨幣/計數類 prop 只能經 `transfer_num` 在實體間
  移動;裸增量須經審查。
- (P11)10. space 是日誌的投影:一切地形變更都是事件;`snapshot()`
  含 space;fork 不共享可變 space。
- (P12)11. 對抗結果(含成敗**與量級**)由裁決層決定;「合法但失敗」
  commit 為失敗事件,不是 rejection——後半句由 Phase 9 commit 生效,
  量級部分由 Ph12 生效(檔位 × 引擎倍率 + 量級守衛;prop 語意由不可變
  的 `PropClasses` 世界設定裁定,LLM 不可鬆綁)。base 取自武器資料 +
  擲骰仍為續作。
- (P13)12. 一切 LLM 感知經 `render_actor_view` 的可見性過濾;不得
  旁路洩漏 concealed 實體。
- (P15)13. 長動作的開始/完成/中斷各為獨立事件,replay 須完整重現。
