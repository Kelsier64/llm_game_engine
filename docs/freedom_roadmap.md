# 邁向「超級自由」:架構評估報告與演進計畫書

> 撰於 2026-07-10,基於 commit `b251d89` 的完整程式碼審閱。
> 本文是規劃文件;引擎的現況描述以 `docs/architecture.md` 為準。

## 0. 摘要

**結論:不需要重寫。** 四個核心決策(事件日誌唯一正典、提案/裁決分離、
玩家 NPC 共用管線、事件驅動時鐘)全部站得住,所有缺口都能以「加層」或
「小手術」解決。但有兩項會動到日誌格式層級的合約(space 事件化、長動作),
**成本是時間的函數**——趁現在沒有存檔相容性包袱時做是小手術,拖到內容
累積後就會變成大改。

當前最大的單一風險不是表達力不足,而是**「語言即作弊碼」**:純結構化
效果(`set_prop` / `modify_num` / `create_entity`)完全繞過合理性審查
(`resolve/pipeline.py:226-227` 只在步驟含 `Custom` 時送審),玩家只要
說服 proposer 就能憑空生錢、隔空開鎖、單方面重傷 NPC。這是 Phase 8 的
主題,也是所有階段中性價比最高的一項。

## 1. 目標定義:超級自由的四個維度

「超級自由」不是單一性質,拆開來是四種自由,各自對應不同的架構層:

| 維度 | 意義 | 現況 |
|---|---|---|
| **動詞自由** | 任何行動都能用自由文字表達,不受動作清單限制 | ✅ 已達成——效果代數 + custom 逃生口的設計成立 |
| **後果自由** | 行動的成敗與代價由世界規則裁決,而非行動者自我宣告 | ❌ 缺對抗解析;純效果步驟無審查 |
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
5. **`_reap_casualties` 模式**(`api.py:142`)——「確定性世界規則以系統
   事件落地」的範本,Phase 12 的世界過程直接沿用此模式。
6. **效果代數是封閉集合**——表達力不足時加**具名**效果,永遠不開
   泛用「do anything」效果;那等於把裁決權還給 LLM,架構名存實亡。

## 3. 缺口分析

按嚴重度排序。每項附程式碼依據。

### G1. 純結構化效果繞過審查(遊戲性破產點)

- `resolve/pipeline.py:226-227`:`_review_step` 在步驟不含 `Custom` 時
  直接回傳 `None`——零審查。
- `resolve/expand.py:243-244`:`set_prop` / `modify_num` / `create_entity`
  / `destroy` 落入 `case _:` 原樣通過。
- `core/world.py:170-171`:`SetProp` 驗證只檢查實體存在——不持鑰匙
  `set_prop(strongbox, locked, false)` 合法。
- `core/world.py:172-181`:`ModifyNum` 只檢查數值型別——
  `modify_num(self.coins, +100)` 憑空生錢合法。
- `core/world.py:182-190`:`CreateEntity` 只檢查 id 唯一與地點存在——
  憑空造物合法。

「持鑰匙才能開鎖」「金錢雙邊調整」目前只存在於 prompt
(`llm/prompts.py`),違反了本專案自己的鐵律「guards live in the
validation layer, not the prompt」。玩家會在十分鐘內發現:說服 LLM 比
玩遊戲有效。

### G2. 對抗解析不存在

偷竊 vs 察覺、攻擊 vs 格擋、說謊 vs 識破——結果由**行動方**的 proposer
單方面寫死(對方掉血、物品轉移),plausibility 審查只判「合理與否」,
不判「成功與否」。沒有屬性對抗、沒有隨機性、沒有中立仲裁。這是
「模擬自由」與「敘事自由」的分水嶺。

### G3. 空間不可變,且 `space` 活在日誌之外

- 沒有任何效果能改 `blocked`、`exits`、`landmarks`。
- `core/world.py:75-78`:`replay(space, events, start_time)` 把 space 當
  **外部參數**——它不在日誌裡(genesis 只 create 實體)。空間變更若
  直接加,會破壞「日誌唯一正典」不變量。
- `core/world.py:57`:`fork()` **共用** space 物件(註解明言 "the same
  (immutable) space")——space 一旦可變,dry-run 中的地形效果會污染
  真實世界。space 事件化時 fork 必須同步改為深拷貝(或 copy-on-write)。
- `world.snapshot()`(`core/world.py:282`)只 dump 實體,不含 space——
  重放等價性測試也要跟著擴充。

### G4. 同時性與動作衝突

行動完全序列化,commit 瞬時原子。花 30 分鐘打鐵的動作不可能被打斷,
兩人搶同一把劍等於「先提交者贏」。需要事件模型支援「進行中」狀態
(開始/完成兩事件)+ 反應性喚醒插入中斷。(`note` 檔中「兩個角色動作
有衝突怎麼辦?」即此項。)

### G5. 無視線/信念模型(資訊自由缺席)

- `resolve/view.py:41-52`:co-located 實體**無條件全列**,含 id。沒有
  隱蔽、視線、光照概念;躲在箱子後=不存在的玩法。
- NPC 無「信念 vs 事實」分離:謊言會進 episodic memory,但沒有謠言
  傳播、沒有「NPC 以為的世界」與真實世界的分歧追蹤。
- `speak` 無音量:悄悄話與喊叫在感知路由上等價
  (`api.py:81-85`、`agents/perception.py`)。
- dockyard 場景想做的潛行玩法,目前實際上靠 LLM 自願配合。

### G6. 世界沒有自己的慣性

- Off-screen NPC 凍結(`api.py:287-292`,正確的成本閥)之外,**世界過程**
  也不存在:火不蔓延、麵包不烤好、傷口不惡化、失約不積怨。
- Director(`agents/director.py`)只能注入純敘事事件
  (`commit_world_event`,`api.py:166`),不能改狀態、不能給 NPC 下目標。

### G7. 尺度天花板

- 讀檔 = 全歷史重放(`io/persistence.py` + `replay`),無 snapshot。
- Episodic memory 無上限,promotion/compaction 未實作
  (`agents/memory.py`,docs 自標 reserved);bigram Jaccard 檢索
  (`memory.py:30-34`)對長程承諾(「NPC 答應明天還錢」)偏弱。
- 多 NPC 同場時每玩家回合 LLM 呼叫數線性成長;`max_turns=8`
  (`api.py:250`)是止血不是解法。

### G8. 缺「遊戲」層

引擎是純沙盒模擬器:無目標、任務、勝負(hp 死亡是唯一終局)。超自由
沙盒沒有戲劇管理的下場是「自由但無聊」。Director 是正確的掛載點,但
目前只會下雨。

## 4. 大改 vs 修補的判定

八個缺口分三類:

| 類別 | 缺口 | 性質 |
|---|---|---|
| **純加層**(不動核心合約) | G1、G2、G5、G6、G8 | 往現有掛載點加東西;隨時可做、可增量 |
| **小手術**(動日誌格式合約,要一次做對、**趁早**) | G3(space 事件化)、G4(長動作) | 今天做是 refactor,存檔與內容累積後做是 rewrite |
| **內部件更換**(何時做都不痛) | G7 | snapshot、compaction、embeddings 都是可插拔優化 |

另有一個**慢性風險**:`expand.py` 已是 250 行巨型 match,若守恆律、
對抗觸發、視線規則繼續往裡塞 case,兩年後它是 2000 行泥球——屆時逼你
大改的不是核心架構,而是防線層沒有結構。因此 Phase 8 的第一步是把
guard 重構為可註冊的規則列表,之後的擴充才會一直是加法。

## 5. 效果代數演進

判準:效果代數是「**狀態原語表**」,不是「動詞表」。加效果的唯一理由是
「這種*狀態變化*現有原語表達不出來」。

### 5.1 新增(共 3 個,各綁定一個階段)

**`transfer_num`(Phase 8)——守恆律的結構解**

```
transfer_num: from_id, to_id, key, amount   # 原子:一邊 -amount、一邊 +amount
```

schema 層保證數值守恆;搭配防線把貨幣類 prop 的裸 `modify_num` 正增量
擋下或送審後,「憑空生錢」從*審查要抓的違規*變成*根本表達不出來*。

**`set_blocked` / `set_exit`(Phase 9)——可變地形的最小集合**

```
set_blocked: location_id, tile, blocked            # 炸牆、堵路、挖通道
set_exit:    location_id, name, (to/position/arrival) | remove   # 開門、封橋、暗門
```

第一批作用在 `space` 而非 `entities` 上的效果;**必須**與 replay 手術
同時落地,不可單獨先加(見 G3)。`create_location` 需求出現再議。

### 5.2 修改(1 個,綁定 Phase 11)

`Speak` 加 `volume: whisper | normal | shout`(預設 normal)。決定感知
路由範圍(悄悄話僅目標聽見、喊叫跨房間)。**現在不加**——沒有消費者
的欄位是死欄位;等視線/聽覺層動工時作為其自然一環。

### 5.3 明確不加的

- **動詞效果**(`attack` / `unlock` / `steal` / `buy`):每次 playtest
  看到 `custom+modify_num` 表達攻擊很笨拙都會想加,忍住——動詞效果 =
  回到動作枚舉,是本架構存在理由的反面;攻擊笨拙的解法是 Phase 10 的
  對抗解析層。
- **泛用 do-anything 效果**:裁決權交還 LLM,架構即死。

### 5.4 每個新效果的真實成本鏈(加之前過一遍)

`world.validate_effect` + `world._apply` → replay 等價性測試 →
`expand.py` 守衛 → `prompts.py` 使用說明 → `_wake_listeners` 顯著性
分類 → `view.py` 渲染。schema 十行只是首付款——所以「少而慢」。

## 6. 分階段計畫

延續現有 commit convention(one commit per phase,`Phase N: <summary>`)。
每階段末以 subagent 鏈驗收:scenario-designer(如需新場景)→ player
(體驗)→ 主線修復 → playtester(回歸)。

---

### Phase 8:防線層結構化 + 守恆硬防線(G1)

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
     不再靜默通過(見下)。
4. **審查觸發條件擴充**(`pipeline._review_step`):從「含 Custom」擴為
   「含 Custom **或**任何敏感效果」(影響他人實體、`create_entity`、
   開鎖類 `set_prop`)。`PLAUSIBILITY_INSTRUCTIONS` 同步補充:審「這個
   actor 此刻有沒有正當途徑造成此變化」。

**不變量影響**:無(全部在驗證層)。
**測試**:每條 guard 一個單測;playtester 跑「exploit 劇本」(生錢、
隔空開鎖、秒殺 NPC、憑空造物)確認全部被拒且拒因清楚。

---

### Phase 9:space 事件化(G3)——第一次小手術

**目標**:可變地形,同時修復「space 在正典之外」的結構債。

1. `SpaceGraph` 進入事件流:genesis 事件納入 space(或新增
   `define_location` 系統效果);`replay()` 不再接受外部 space 參數
   (簽名改為從日誌重建)。
2. 新效果 `set_blocked` / `set_exit`(§5.1),`_apply` 作用於
   `world.space`。
3. `fork()` 改為深拷貝(或 copy-on-write)space(`world.py:57`)。
4. `snapshot()` 納入 space;`tests/test_replay.py` 擴充覆蓋地形變更。
5. 守衛(進 Phase 8 的 registry):地形效果一律送審;`set_blocked`
   不得把角色困在無路可出的封閉區(或允許但明示);exit 兩側一致性。
6. `_wake_listeners`:地形變更屬 salient(牆塌了全房間都會看)。
7. 存檔遷移:舊 SQLite 存檔無 space 事件——版本欄位 + 一次性遷移,或
   直接宣告存檔不相容(**目前零玩家,正是宣告不相容的最後窗口**)。

**不變量影響**:第 2 條(replay 等價)定義擴大——`snapshot` 含 space。
**測試**:炸牆後 A* 走新路徑;replay 後地形一致;fork 內地形變更不
污染真實世界。
**驗收**:scenario-designer 出一張以地形改變為核心的場景(如坑道
坍塌/破牆逃獄),player + playtester 過一輪。

---

### Phase 10:對抗解析(G2)

**目標**:對抗行動的成敗由世界裁決,不由行動方宣告。

1. **觸發**:步驟效果的受方含其他**活著的角色**(hp 類 `modify_num`、
   從其持有物 `transfer`、針對性 `custom`)→ 進入對抗裁決,不再由
   Phase 8 的審查直接放行。
2. **裁決機制**:仲裁 agent(small tier)讀雙方 view 摘要 + 相關 props
   (如 `strength`、`stealth`,場景 YAML 種入)+ 一次擲骰(引擎產生,
   放進 prompt),輸出結構化結果:成功/部分成功/失敗 + 理由 + 對
   **提案效果的修訂**(削減 delta、改為失敗事件)。
3. **失敗也是事件**:裁決失敗不等於提案被拒重試——它 commit 一個
   「嘗試但失敗」的事件(custom + note),世界與旁觀者都看見。這與
   現有 rejection(格式/合法性問題,重試)是不同語意,管線需區分
   「不合法」與「合法但失敗」。
4. **重放安全**:隨機性活在裁決層,日誌只記修訂後的 effects——重放
   確定性天然保持(§2 第 2 點),不需要在事件裡存種子。

**不變量影響**:無(裁決在 commit 之前)。
**測試**:仲裁 agent 用 `TestModel` 固定輸出;管線測試覆蓋「合法但
失敗」路徑。
**驗收**:playtester 以 fighter/thief 風格壓測 tavern 與 dockyard;
確認「說服 LLM」不再穩贏。

---

### Phase 11:資訊自由——視線、聽覺、隱匿(G5)

**目標**:潛行與欺騙成為真玩法。

1. **隱匿模型**(最小版):實體 prop `concealed`(藏身/藏物,經對抗
   裁決取得);`render_actor_view` 過濾 concealed 實體(對 owner 與
   高感知檢定者除外)。`view.py` 是唯一入口,一處改全系統生效。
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

### Phase 12:世界過程 + 導演升級(G6、G8)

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

### Phase 13:長動作與可中斷(G4)——第二次小手術

**目標**:動作有持續期,可被打斷;動作衝突有語意。

1. `Event` 增加活動語意:長動作拆「開始事件」(宣告佔用 + 預期完成
   時間,掛 `Scheduler`)與「完成事件」(實際效果落地);兩者之間
   actor 有 `busy` 狀態。
2. 反應性喚醒可插入:被攻擊/被喊話時,busy actor 的 NPC 決策(或
   玩家)可選擇中斷(commit 一個「中斷事件」,取消排程的完成事件)。
3. 衝突語意:兩個 actor 對同一資源的動作,後到者在 expand 階段看見
   資源已被佔用(prop 或 busy 狀態)→ 正常 rejection 或轉入對抗裁決。

**為何最後做**:依賴 Phase 10(中斷的對抗)與 Phase 12(排程效果的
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
3. 動日誌格式的變更(Phase 9、13)獨立成 phase、附遷移(或明示不
   相容)、先擴 `test_replay` 再動手。
4. 任何新 agent 呼叫必須把 `UnexpectedModelBehavior` / `ValidationError`
   轉為可重試的 rejection(現有不變量第 6 條)。
5. 每個 phase 結束跑 subagent 驗收鏈,結果記入
   `docs/playtest_report.md`。

## 8. 不變量清單的未來版本(隨階段生效)

現有 8 條(`docs/architecture.md`)不動,依階段追加:

- (P8)9. 資源守恆:貨幣/計數類 prop 只能經 `transfer_num` 在實體間
  移動;裸增量須經審查。
- (P9)10. space 是日誌的投影:一切地形變更都是事件;`snapshot()`
  含 space;fork 不共享可變 space。
- (P10)11. 對抗結果由裁決層決定;「合法但失敗」commit 為失敗事件,
  不是 rejection。
- (P11)12. 一切 LLM 感知經 `render_actor_view` 的可見性過濾;不得
  旁路洩漏 concealed 實體。
- (P13)13. 長動作的開始/完成/中斷各為獨立事件,replay 須完整重現。
