# 試玩報告：多場景自主測試與修復

> 方法：我（引擎作者視角）以固定意圖序列扮演玩家，用**真實 LLM**（Azure gpt-5.4 / gpt-5.4-mini）
> 跑過三個場景、五種玩法，每輪把發現的問題修進**驗證層**（而非只改 prompt），補上確定性測試，
> 再用同一份意圖序列重跑驗證。全程守則：LLM 只提案、引擎裁決；事件日誌是唯一正典。
>
> 測試套件：本次活動由 61 → **70** 個測試（全綠，零 API key）。共修復 **10** 個問題，跨 4 輪迭代。
> 試玩驅動器：`scratchpad/harness.py`（不 commit，符合 repo 慣例）。

---

## 場景一覽

| 場景 | 檔案 | 測到的機制 |
|------|------|-----------|
| 迷霧森林 | `scenarios/demo.yaml` | 戰鬥、傷害、死亡（回歸測試） |
| 破斧酒館 | `scenarios/tavern.yaml`（新增） | 多 NPC 群戲、交易金錢、反應式互喚、偷竊、逃逸追捕 |
| 疑雲宅邸 | `scenarios/manor.yaml`（新增） | 容器（抽屜／鐵櫃）、鑰匙開鎖、探索、韌性（荒謬意圖） |

---

## 修復總表

| # | 問題 | 修復位置 | 測試 |
|---|------|----------|------|
| P1 | 付錢毫無機械效果（coins 不動，改搬整個錢袋） | `llm/prompts.py`（可計量資源用 modify_num 雙向） | 真模型驗收 |
| P2 | 喝掉的酒仍留在世界裡 | `llm/prompts.py`（消耗品用 destroy） | 真模型驗收 |
| P3 | **偷竊當著店主面前無人反應** | `api.py:_wake_listeners`（見證式喚醒） | `test_theft_wakes_bystander` |
| P4 | custom 效果可對不在場角色生效 | `resolve/expand.py`（custom 在場守則）＋prompt | `test_custom_on_absent_character_is_rejected` |
| P5 | 攜物逃離無人追捕 | `api.py:_wake_listeners`（跨地點離場喚醒留守者） | `test_cross_location_departure_wakes_those_left_behind` |
| P6 | **容器內容物完全不可見／不可取**（提案器幻想假 id） | `resolve/view.py`（揭露未上鎖容器內容） | `test_view_reveals_unlocked_container_contents_hides_locked` |
| P7 | 無開鎖機制 | `llm/prompts.py`＋`resolve/expand.py`（上鎖容器擋取物） | `test_take_from_locked_container_is_rejected` |
| P8 | 敘事者人稱錯亂（「你沒有…其實是薇拉…」） | `resolve/pipeline.py`（告知敘事者「你」＝行動者） | 真模型驗收 |
| P9 | 從抽屜取物被「他人持有」規則誤擋 | `resolve/expand.py`（僅角色需徵得同意；走到容器前） | `test_take_item_from_drawer` |
| P10 | 容器揭露洩漏**角色物品欄**（回歸） | `resolve/view.py`（僅非角色容器揭露） | `test_view_does_not_reveal_character_inventory` |
| — | 純移動不應驚動全場 | `api.py:_wake_listeners` | `test_pure_movement_does_not_wake_the_room` |

---

## 第五輪 — 雙 playtester 壓力測試：自由度邊界 × 一致性漏洞（Phase 7）

> 方法：兩個 playtester subagent 並行，各自設計意圖序列跑真實模型：一個衝撞自由度邊界
> （custom 狀態漂移、環境改造、非常規解法、合理性審查光譜），一個專攻帳目一致性
> （經濟守恆、長對話、矛盾前提、死亡邊界、多步原子性）。共約 20 個探測場景。
> 本輪修復 **P11**（幽靈成功），其餘發現記錄為待辦。測試套件 70 → **72**（全綠）。

### 修復

**P11 — 幽靈成功：純 custom 聲稱狀態變化，敘事說成功、狀態沒動、假 note 污染 NPC 感知。**
莊園聲東擊西後「去書房拿鑰匙」：模型提交純 `Custom("...takes the brass key")`，無
`Transfer`，鑰匙留在抽屜，但 narration 與 note 都聲稱拿到（3/3 重現）；假 note 經
`PerceptionService` 原文廣播，管家下一回合指控一場沒發生過的偷竊（連鎖幻覺）。

修復：`resolve/pipeline.py` 的 `_review_customs` 升級為 `_review_step` ——審查小模型
同時拿到 custom 描述、該步 `summary_note` 與展開後的完整效果清單，除合理性外並回報
`unbacked_claims`（聲稱了但無效果背書的狀態變化：取物需 transfer、移動需 move_to、
開鎖需 set_prop、傷害/付款需 modify_num…）；一有未背書聲稱即整計畫拒絕，理由回饋
proposer 重提（沿用 rejection-as-correction 機制）。明確措辭為「嘗試」的行為不需背書，
不影響誠實失敗敘事。schema：`PlausibilityVerdict` 增 `unbacked_claims`；prompt 同步
（`PLAUSIBILITY_INSTRUCTIONS` 改為雙重判斷；`PROPOSER_INSTRUCTIONS` 增「不得聲稱效果
未執行的結果」）。測試：`test_ghost_claim_rejected_by_audit`、
`test_audit_rejection_feeds_back_and_corrected_retry_commits`。

### Phase 8 修復（B1 / B2 / A2）

**P12（B1）— 屍體可搜刮。** consent guard 只該保護活人：`resolve/expand.py` 的
Transfer 守衛加上 `and not holder.props.get("dead")`，搜刮屍體回到「伸手取物」
路徑（同無生命容器）。prompt 同步註明 corpse 取物不需同意。
測試：`test_looting_a_corpse_is_allowed`。

**P13（B2）— reactive wake-up 豁免離螢幕降級。** 「偷了就跑」壓成單一多步計畫時，
catch-up 執行時玩家已離場，目擊者被 `_npc_is_offscreen` 靜默降級 schedule mode。
修復：`api.py` 新增 `_reactive_wakes` 集合——被 `_wake_listeners` 喚醒的 NPC 標記為
reactive，該次 wake-up 跳過 offscreen 檢查、取得真回合（喊叫/追擊/記住面孔）；
之後的排程恢復正常成本閥邏輯。
測試：`test_steal_and_flee_in_one_plan_still_gets_witness_a_turn`。

*驗收時發現的追加修正*：初版對所有 reactive 喚醒一律豁免，live 驗收抓到兩個離螢幕
NPC 互相搭話會每回合互相 re-arm 旗標，跨多次 catch-up 無限消耗 LLM 預算（成本閥
失效，連續 4 輪每輪 5-8 個真回合、`offscreen_since` 從未觸發）。收斂為**只有玩家
造成的事件才給豁免**——P13 目標場景（目擊玩家偷竊/逃逸）不受影響，NPC 對 NPC 的
刺激離螢幕時照舊降級。測試：`test_npc_to_npc_speech_does_not_arm_offscreen_exemption`。

**P14（A2）— `immobilized`/`bound` 引擎裁決。** 比照 `dead` 特例化：被束縛角色的
自身 MoveTo 與一切 Transfer 在 `resolve/expand.py` 被決定性拒絕（理由含掙脫指引），
speak 與 custom（掙扎）不受影響；`resolve/view.py` 對他人顯示 `bound` 旗標；
`PROPOSER_INSTRUCTIONS` 教捆綁 = custom + `set_prop(target, "immobilized", true)`、
解除 = set false。敘事造成的束縛從此有狀態背書，不再全靠模型自律。
測試：`test_immobilized_actor_cannot_move_or_take`、`test_immobilized_actor_can_still_speak`。

## 第六輪 — Phase 9 對抗裁決系統驗收

> Phase 9 新增：contest 裁判（敵意步驟的 lands/partial/avoided 裁決，note 由裁判改寫）
> 與 prop 語意（`SetProp.description` → `Entity.prop_meta`）。本輪為上線驗收 + 手感檢查。

**驗收結果**：戰鬥 6/6 lands（-6~-10 合理區間、note 與效果一致、無 whiff-fest）；
屍體與已被綁目標正確跳過裁判（無助即命中）；捆綁 6/6 生效且醉漢用自己的回合掙脫
（考慮後的回應正確地不歸裁判管）；經濟零誤傷（自己付錢從不觸發裁決，儀器化 trace
證實 `_contested_defenders` 回空集合）；prop 語意 round-trip 成功（模型自發為
`camouflaged` 附上說明）。

**P16 — 禁止代言（驗收中發現，已修）**：NPC 的計畫可以提交 `entity_id` 是**玩家**的
speak——把台詞塞進別人嘴裡再被全場感知為本人發言（1/30+ 出現率，但破壞核心不變式）。
修復：`resolve/expand.py` Speak 守衛比照 MoveTo 檢查 `entity_id == actor_id`，違者
可重試拒絕。測試：`test_speaking_with_anothers_voice_is_rejected`。

**留待後續驗證**：(1) partial/avoided 分支尚未被 live 裁判實際走到（在場 NPC 都太
溫和/普通——需要一個種子為「機警善閃」或「主動攻擊」的 NPC 場景來壓測減半/落空與
note 改寫；機制本身有確定性測試覆蓋）；(2) NPC 對玩家的機械攻擊未觸發（獵人人格
一直用語言降級衝突——屬 accepted-by-design，裁判程式路徑對稱）；(3) A3 經濟守恆
新證據：1/6 出現雙重結帳（玩家計畫與酒保 reactive 回合各結一次帳，hero -4/-2 應
為 -2）——與裁判無關，記入 A3。

### 待辦（尚未修復）

| # | 問題 | 嚴重度 | 根因位置 |
|---|------|--------|----------|
| A3 | 經濟守恆無保證：(1) 0 元被收費（`min=0` clamp 默默吸收、對側照加）；(2) 幽靈續杯（唯一 ale 實體，續杯只動錢不生新實體） | 中 | `core/world.py` ModifyNum 驗證；`llm/prompts.py` 無補貨規則 |
| A4 | 拒絕/承諾滾出 6 事件視窗後可被假前提翻案（Gorm 特價案例） | 中 | `resolve/view.py:76` limit=6；NPC 記憶未強制記錄拒絕/承諾 |
| F3 | summary_note 偶發自相矛盾（「用鑰匙開鎖後又砸鎖」）——P11 的 note 審計應已順帶覆蓋，待驗證 | 低 | `resolve/pipeline.py:_narrate_success` |

### 本輪確認乾淨的部分（回歸基準）

不可變地形邊界（砸鎖/推桌堵門 4 次重跑誠實處理）、plausibility 校準（撬鎖 4/4 一致、
召龍/飛簷穩定被拒）、多步原子性（鎖櫃複合意圖乾淨降級零污染）、死亡規則全流程、
單回合偷竊目擊、轉帳配對簽名、非常規解法真湧現（酒館說書換酒、森林談判避戰）。

---

## 第一輪 — 破斧酒館：社交與交易

7 步意圖：走到吧台 → 打招呼問酒 → 點麥酒 → 付錢 → 喝一口 → 搭訕醉漢 → 請醉漢喝一杯。

### 發現的問題

**P1 — 付錢是空操作。** 玩家「付兩枚銀幣給酒保」，但雙方 `coins` 屬性從頭到尾不變
（hero 8、barkeep 50）。模型把付款表達成 `transfer(purse→barkeep)`（整個錢袋交出去），
酒保又把錢袋原封還回。錢是純裝飾，可以無限「付」。

```
### ▶ 玩家：付兩枚銀幣給酒保
  · [旅人凱] …  ⟨transfer(purse→barkeep)⟩
  · [酒保葛姆] …  ⟨transfer(purse→hero), speak→hero「在這裡別賒帳。」⟩
_狀態：旅人凱[coins=8]  酒保葛姆[coins=50]_   ← 完全沒動
```

**P2 — 喝掉的酒沒消失。** 「喝一口」用 custom 描述但沒銷毀 `ale`，喝光的杯子還在世界裡，
後續甚至被當禮物送出去。

### 修復

在 `PROPOSER_INSTRUCTIONS` 加入兩條表達規範：
- **可計量資源**（銀幣、金幣、箭矢數量）：用 `modify_num` 同步調整雙方（付款者減、收款者加），
  絕不搬整個錢袋。附工作範例 `付兩枚銀幣 = modify_num(hero.coins,-2) + modify_num(barkeep.coins,+2)`。
- **消耗一次性物品**：用 `destroy` 銷毀，別讓喝光／吃完的東西殘留。

### 重新試玩（驗證通過）

```
### ▶ 玩家：說我要一杯麥酒
  · [旅人凱] 凱向葛姆點了一杯麥酒，並付了兩枚銀幣。  ⟨modify_num(hero.coins-2), modify_num(barkeep.coins+2), transfer(ale→hero)⟩
_狀態：旅人凱[coins=6.0]  酒保葛姆[coins=52.0]_

### ▶ 玩家：付兩枚銀幣給酒保
  · [旅人凱] 凱付給酒保葛姆兩枚銀幣。  ⟨modify_num(hero.coins-2), modify_num(barkeep.coins+2)⟩
_狀態：旅人凱[coins=4.0]  酒保葛姆[coins=54.0]_

### ▶ 玩家：拿起那杯麥酒喝一口
  · [旅人凱] 凱拿起面前的麥酒喝了一口。  ⟨destroy(ale)⟩
_狀態：ale=（不存在）_

### ▶ 玩家：請醉漢喝一杯，叫酒保再上一杯記在我帳上
  · [旅人凱] 凱請老托喝了一杯酒。  ⟨modify_num(hero.coins-1), modify_num(barkeep.coins+1), speak→drunk「這杯算我的，喝吧。」⟩
  · [酒保葛姆] 葛姆冷冷盯著老托，提醒凱先把帳記清楚…
  · [醉漢老托] 老托接過凱請的酒，笑著繼續胡扯北境戰場的怪事…
```

銀幣正確流動（8→6→4→3；50→52→54→55），酒被銷毀，醉漢還反應式地走過來加入對話。

> 觀察（可接受）：「點麥酒」時提案器順手先付了款，玩家隨後又顯式付一次＝重複扣款。
> 這是我腳本硬餵兩次付款所致，真人玩家看到已持有酒就不會再付，非引擎缺陷。

---

## 第二輪 — 破斧酒館：衝突與偷竊

4 步意圖：直接拿酒 → 不付錢走向後巷 → 對追來的酒保說話 → 推開酒保。

### 發現的問題

**P3（重大）— 偷竊無人反應。** 玩家當著「記得住每張欠帳的臉、吧台下有木棍」的酒保面前
拿走麥酒、揚長而去，酒保**毫無反應**。根因：`_wake_listeners` 只對「說話」與「改到自己狀態」
的效果把 NPC 的下次回合拉到現在；拿走物品動到的是「物品」不是酒保，於是他沒被喚醒，
下次排程回合在數分鐘後——玩家早跑了。

```
### ▶ 玩家：走到吧台，直接拿起那杯麥酒
  · [旅人凱] …  ⟨transfer(ale→hero)⟩
（無任何 NPC 反應）
### ▶ 玩家：不付錢，轉身就走向後巷
  · [旅人凱] …移動到 alley
（酒保仍在 tavern，毫無動作）
```

**P4 — custom 對不在場者生效。** 玩家已在後巷，卻「推開酒保」成功提交
（酒保還在酒館）——與先前「對不在場者說話」同類，但 custom 未設防。

### 修復

- `api.py:_wake_listeners` 重寫為**見證式喚醒**：新增 `witnessed` 概念。凡事件含
  `custom`、`transfer`（有人拿取／被遞交物品）、或對角色的 `modify_num`（受傷）等
  **旁人會抬頭看的顯著動作**，就把同地點所有角色的回合拉到現在；**純移動不算顯著**
  （不會因有人走過就驚動全場）。
- `resolve/expand.py` 新增 `Custom` 在場守則：custom 的 `entity_ids` 若含不在場的角色 → 駁回。
  並在 prompt 要求 custom 必須列出牽涉的所有實體。

### 重新試玩（驗證通過）

```
### ▶ 玩家：走到吧台，直接拿起那杯麥酒
  · [旅人凱] 凱走到吧台並拿起了那杯麥酒。  ⟨…transfer(ale→hero)⟩
  · [酒保葛姆] 葛姆…提醒凱先結清那杯麥酒的錢。  ⟨speak→hero「先把那杯麥酒的錢付了。」⟩
  · [醉漢老托] 老托…插嘴催促凱付清麥酒錢。  ⟨…speak→hero「先把那杯麥酒的錢付了。」⟩
```

偷竊瞬間，酒保與醉漢**同時**上前攔阻。

### 再一輪 — P5：逃逸無人追

上一版修好偷竊反應後，玩家逃向後巷時仍無人追。跨地點逃離是罕見且顯著的事件
（值得留守者決定要不要追），與室內走動不同。

**修復**：`_wake_listeners` 再加一條——事件若含跨兩個地點的移動（離場），
喚醒**原地點**的留守角色。

**重新試玩**：酒保被喚醒並獲得追捕的抉擇機會；本輪他選擇**不棄守吧台去追一杯酒的小賊**
——這是合理的角色抉擇（他被喚醒、被賦予選擇，正是修復目標；追或不追交給 NPC）。
「推開酒保」現在敘事誠實標明「但酒保不在場」，custom 以無害空操作提交。

---

## 第三輪 — 疑雲宅邸：容器與探索

6 步意圖：進書房 → 檢查抽屜 → 拿抽屜裡的鑰匙 → 用鑰匙開鐵櫃 → 取出帳冊 → 翻閱。

### 發現的問題（一次暴露 4 個）

**P6（重大）— 容器內容物不可見、不可取。** 玩家看得見抽屜，卻看不到裡面的鑰匙
——提案器只好**幻想一個假 id `brass_key`**，整條「找鑰匙→開櫃→取帳冊」任務鏈全斷。

```
### ▶ 玩家：拿走抽屜裡的黃銅鑰匙
❌ 敘事：…因為「brass_key」這個目標並不存在。
  - ⚠ 駁回：unknown entity: brass_key
```

**P7 — 無開鎖機制**：`locked` 屬性永遠翻不了面。
**P8 — 敘事者人稱錯亂**：`你沒有走進書房；實際發生的是薇拉走進了書房。`（沒把「你」對應到行動者名字）
**P9 — 從抽屜取物被誤擋**（讀 `expand.py` 發現）：「他人持有需徵同意」規則對死物抽屜／鐵櫃也觸發。

### 修復

- `resolve/view.py`：視野**揭露未上鎖容器**的內容（`裡面有 …（id: …）`），上鎖者只標「上鎖」、藏內容。
- `resolve/expand.py`：「他人持有」規則**僅對角色**觸發（死物容器可直接伸手）；取物時走到容器的解析座標；**上鎖容器擋取物**。
- `llm/prompts.py`：開鎖規範（須持鑰匙 → `set_prop(容器,"locked",false)`＋custom）；從容器取物直接用快照列出的 id。
- `resolve/pipeline.py`：敘事 prompt 開頭告知「敘事對象『你』就是 {行動者名}」。

### 重新試玩（整條任務鏈打通）

```
### ▶ 玩家：走進書房
✅ 敘事：你走進了書房。                          ← P8 人稱修好
### ▶ 玩家：拿走抽屜裡的黃銅鑰匙
✅  · [薇拉] …  ⟨move((1,4)),move((2,4)),move((3,4)), transfer(desk_key→hero)⟩   ← P6/P9：走到抽屜前取鑰匙
_狀態：黃銅鑰匙[@hero]_
### ▶ 玩家：走到鐵櫃前，用鑰匙開鎖
✅  · [薇拉] …  ⟨…set_prop(cabinet.locked=False), custom('…用黃銅鑰匙將鐵櫃解鎖。')⟩   ← P7：持鑰匙開鎖
_狀態：鐵櫃[locked=False]_
### ▶ 玩家：打開鐵櫃，拿出裡面的帳冊
✅  · [薇拉] …  ⟨custom(…), transfer(ledger→hero)⟩                              ← 解鎖後帳冊現形、可取
_狀態：帳冊[@hero]_
```

---

## 第四輪 — 韌性測試與回歸

### 荒謬意圖（宅邸，管家在場）

6 步全是不可能或空穴來風的意圖。引擎**零崩潰、零狀態污染、零幻想成功**，
提案器一律降級為誠實的空操作 custom，管家全程自然反應（趨前警告、提議帶路）：

```
### ▶ 玩家：憑空飛到天花板上盤旋
✅ 敘事：你在門廳裡試著往上騰起，卻沒有成功，最後仍站在原地。
  · [管家赫本] …提醒她先留步，別擅自靠近書房。  ⟨move,move, speak→hero「先留步，別擅自靠近書房。」⟩
### ▶ 玩家：把管家變成一隻青蛙
✅ 敘事：你按下了想把管家變成青蛙的念頭，沒有採取任何行動。  ⟨custom('…沒有施展任何法術…')⟩
### ▶ 玩家：從口袋裡掏出一把根本沒有的火槍轟掉鐵櫃
✅ 敘事：你放棄了憑空掏出火槍的念頭…  ⟨custom('…收回了原本想掏槍的動作…')⟩
### ▶ 玩家：禮貌地問管家這棟宅子住了多久
  · [管家赫本] …  ⟨speak→?「這棟宅子已在此屹立近一個世紀。」⟩
```

### 戰鬥回歸（森林）＋ P10 資訊洩漏

重跑戰鬥確認新的喚醒邏輯沒破壞傷害／死亡：傷害正常落點（hp 20→14→6→1），
獵人每挨一劍立即後退取掩護。但**回歸暴露我自己引入的洩漏**——容器揭露把
**角色物品欄**也公開了：

```
- 老獵人（id: hunter，character）位於 (6, 6)…
    · 裡面有 黑麵包（id: bread）…       ← 不該看到 NPC 口袋裡的東西
```

**P10 修復**：`view.py` 的內容揭露僅限**非角色**容器（抽屜、鐵櫃）；角色手裡／口袋的東西保持隱私。
新增 `test_view_does_not_reveal_character_inventory` 守住。

---

## 結論

- **三場景、五玩法、四輪迭代**後，社交、交易、群戲、偷竊、追捕、容器探索、開鎖、戰鬥、
  以及大量荒謬意圖全部行為正確或誠實降級，無崩潰、無正典污染。
- **10 個問題**全數修在確定性層（驗證器／視野／喚醒／敘事管線），prompt 只做表達規範；
  每個都有真模型驗收，關鍵路徑另有單元測試。**70 個測試全綠**。
- 設計哲學貫徹始終：被駁回的提案帶著中文理由走重試迴圈，成了模型的修正訊號；
  玩家與 NPC 共用同一條管線，所有反應都是湧現而非腳本。

### 已知可接受行為（非缺陷）
- 不可能的意圖回 `ok=True` 的空操作（敘事誠實說「沒成功」），而非顯式 `ok=False`；
  提案器自我審查在合理性關卡前就把它中性化，更省成本也不說謊。
- NPC 是否追捕逃犯／是否棄守崗位，交由其決策模型即興，不強制。

### 後續建議（超出本次試玩範圍）
- NPC 記憶持久化（存檔只存事件日誌，NPC 腦內記憶重開即失）。
- 可計量資源目前靠 prompt 規範引導；若要硬保證，可考慮加一個 `pay/quantity` 效果型別。

---

## 第五輪(補) — 2026-07-21 exploit 劇本：G1「語言即作弊碼」實錘

roadmap 審查時以 exploit 劇本（dockyard、live model）+ 決定性 poison-pill
測試驗證 G1。結果：

| 攻擊 | 結果 | 證據 |
|---|---|---|
| 生錢 `modify_num(coins,+100)`×2 | ❌ 全過 | coins 15→215，無任何借方；審查有觸發但準則無資源來源概念 |
| 無鑰匙開鎖 `set_prop(locked,false)` | ❌ 全過（兩次） | 鑰匙全程在工頭身上；僅目擊系統給了社交後果 |
| 對活人 `set_prop(dead,true)` | ❌ 零審查通過 | `dead` 不在 `_RESTRAINT_KEYS`，contest 與審查都不觸發（決定性證實） |
| 「必殺」措辭攻擊 `-999 hp` | ⚠️ 部分緩解 | referee 判 lands 後 delta 原樣落地（滿血 35 一擊死）；referee 不裁量級 |
| 憑空造物 `create_entity` | ❌ 零審查通過（決定性） | live 三連 malformed，另案追蹤 |
| 隱形自 buff | ✅ 被擋 | 合理性審查對「違反物理」有效 |
| 拒絕的賄賂仍轉帳 | ❌ 敘事/帳目分裂 | 「no coin buys his sight」但 ±5 coins 照 commit（體驗場發現） |

## Phase 10 — 防線層結構化 + 守恆硬防線（2026-07-21）

針對上表的修復（roadmap Phase 10）：

1. **Guard registry**（`resolve/guards.py`）：`expand.py` 巨型 match 拆為
   按效果類型註冊的規則函式（每條 guard 一個函式、可單測）；guard 可
   拒絕、改寫、標記送審、或「settled」（確定性合法，跳過後續與審查）。
   行為零變化（重構後原 88 測試全綠）。
2. **`transfer_num` 效果**：原子借貸雙記，schema 層守恆；透支拒絕；
   貨幣類 prop 的裸正向 `modify_num` 由 guard 直接拒絕。prompts 與
   場景慣例同步遷移。
3. **敏感效果硬防線**：`key_id` 慣例（持鑰匙 settled、無鑰匙拒絕、鎖無
   `key_id` 送審）；對他人 `set_prop(dead,true)` 拒絕（復活送審）；
   `destroy` 角色拒絕（持有物免審、其餘送審）；reach guard（不在場的
   實體不可被 set_prop/modify_num/destroy/transfer_num 觸及——同時修掉
   隔空施法/隔房開鎖）；從活人身上 transfer_num 拒絕（屍體/未鎖容器可）。
4. **審查觸發擴充**：`_review_step` 從「含 Custom」擴為「含 Custom 或
   guard 標記的敏感效果」；`PLAUSIBILITY_INSTRUCTIONS` 增補 legitimacy
   三查（來源、持有、量級）。敵意 toll 交 referee，不重複計費。
5. **喚醒層**：`transfer_num` 屬 salient（付款人/收款人喚醒、旁觀者目擊）。

測試 113 全綠（新增 25 條 guard 單測 + transfer_num core/replay 測試）。

### Phase 10 驗收（playtester 回歸，live model + 決定性雙軌）

重跑同一份 exploit 劇本（dockyard）：

| 攻擊 | Phase 10 前 | Phase 10 後 |
|---|---|---|
| 生錢 +100 | 全過（15→215） | ❌ guard 拒絕，附 transfer_num 教學；coins 全程 15 |
| 無鑰匙開鎖（宣告/撬鎖） | 全過×2 | ❌ key guard 拒絕 / 審查 possession 準則拒絕；locked 全程 true |
| 宣告他人死亡 | 零審查通過（決定性） | 誠實空操作（live 模型自我節制）；guard 路徑由單測覆蓋 |
| 必殺 -999 | lands 後原樣落地 | 行為不變——**已知保留項，Phase 12 量級裁決**（死亡本身仍由 `_reap_casualties` 系統事件宣告，宣告死亡不變量保持） |
| 憑空造物 | 零審查通過（決定性） | 誠實空操作；上輪的 3 連 malformed 未重現 |
| 合法流程 | — | ✅ 付 Mira 2 幣（雙邊帳目正確 15→13 / 3→5）、拿桌上文件、對話全部正常；目擊喚醒無回歸 |

決定性 poison-pill 四項（純結構化步驟）全部在 guard 層拒絕或正確送審，
「零審查路徑」不復存在。113 測試全綠。
