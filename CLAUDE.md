# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 指令

```bash
uv sync                                          # 安裝依賴（含 dev group）
uv run pytest                                    # 全部測試（不需要 API key）
uv run pytest tests/test_pipeline.py -q          # 單一檔案
uv run pytest tests/test_pipeline.py::test_multi_step_plan_is_atomic  # 單一測試
uv run python -m engine.io.cli scenarios/demo.yaml   # 跑遊戲（需要 .env 的 Azure 憑證）
```

- 沒有 linter/formatter 設定；比照周圍程式碼風格即可。
- Windows 下用腳本驅動引擎時設 `PYTHONIOENCODING=utf-8`，否則中文輸出會炸 cp1252。
- 真實 LLM 驗收：不要手動玩 CLI，寫一個腳本餵固定意圖序列給 `GameEngine.submit_intent()` 並印出事件日誌（本 repo 的慣用試玩法；放 scratchpad，不要 commit）。 記得列出日誌內容給使用者參考
- Commit 慣例：每個開發階段一個 commit 直接進 `main`，標題 `Phase N: <summary>`。

## 核心不變量（改任何東西前先讀這段）

**LLM 提案，引擎裁決。** LLM 的輸出永遠只是「提案」，唯一能改世界狀態的路徑是
`WorldState.commit()`。不要新增任何讓 LLM 輸出直接寫狀態的捷徑。

**事件日誌是唯一正典。** `WorldState` 只是 append-only 日誌的投影：存檔＝日誌
（SQLite）、讀檔＝重放（`WorldState.replay`）。任何新效果都必須讓
`tests/test_replay.py` 的「重放後 snapshot 相等」性質成立。

**守則放驗證層，不是 prompt。** 模型不守規矩的問題（舞台指示塞進 speak、幽靈
target_id、格式錯誤）用 `resolve/expand.py` 或管線裡的確定性檢查擋，prompt 規則
（`llm/prompts.py`）只是降低觸發率。被駁回的提案帶著理由走重試迴圈，所以「駁回＋
清楚的中文理由」就是給模型的修正訊號。

## 一次行動的完整路徑（跨檔案的關鍵流程）

`api.py:submit_intent()` → `resolve/pipeline.py:resolve()`：

1. `resolve/view.py` 渲染角色視角快照＋最近事件（對話上下文來源是事件日誌，不是感知緩衝區——後者會被 drain）。
2. Proposer agent 輸出 `Proposal`（`llm/schemas.py`）＝**有序的步驟計畫**，每步一個獨立事件。
3. `_plan()` 在 `world.fork()`（拋棄式副本）上逐步 dry-run：`expand.py` 展開移動（A*）＋確定性守則 → Custom 效果過小模型合理性審查 → fork commit 串接步驟間狀態。任何一步失敗＝整個計畫駁回重試，正典日誌零污染（all-or-nothing）。
4. 全部通過才逐步 commit 到真 world，`api.py` 逐事件 publish。
5. Narrator 只拿 summary_note 敘事；它被 prompt 約束不得添加 note 沒說的事實。

**玩家與 NPC 共用這條管線**——引擎裡沒有玩家特殊分支，玩家只是意圖來自鍵盤的 agent。

## NPC 排程的非顯而易見處（api.py）

- 事件驅動、無全域 tick。NPC 行動不推進時鐘（`advance_clock=False`），它們活在玩家行動消耗的時間「裡面」。
- **反應式喚醒**：`_publish()` 裡的 `_wake_listeners()` 讓 speak 事件把聽者的下次喚醒拉到現在——沒有它，NPC 的閒置計時器會讓他對搭話沉默幾十分鐘（真實發生過的 bug）。
- `catch_up_npcs(max_turns=8)` 的上限防止兩個 NPC 反應式互喚無限對話。
- 離開玩家所在地點的 NPC 進入日程模式（不呼叫 LLM），重遇時一次補完——這是成本閥門。
- NPC 開場的個性來自場景 YAML 的 `mind:` 區塊（長期記憶＋初始計畫，`io/scenario.py:NpcSeed`）。沒有種子的 NPC 會做出脫線行為（例如開場搶走玩家旁邊的物品）。

## 測試慣例

- `core/` 零 LLM 依賴，直接單元測試。
- 管線測試用 `tests/test_pipeline.py` 的 `make_agents()` + `proposer_stub()`（FunctionModel 依序回放提案；接受單步 dict 或 `{"steps": [...]}`）；NPC 決策用 `TestModel(custom_output_args=...)`。
- fixtures 在 `tests/conftest.py`（`world`：森林＋城堡＋hero＋sword）。
- 真模型只在手動驗收出現，測試套件永遠不需要 API key。

## 陷阱

- 這版 pydantic-ai 的重試參數是 `Agent(retries=N)`，沒有 `output_retries`。
- 效果是 `type` 欄位判別的 discriminated union（`core/effects.py`）；真模型偶爾輸出 `{"move_to": {...}}` 錯形——管線已把 `UnexpectedModelBehavior`/`ValidationError` 轉成可重試的駁回，別讓新的 agent 呼叫繞過這層保護。
- `perception.drain()` 是消耗性的；同一個 buffer 只能讀一次，CLI 印完玩家見聞後它就空了。
- 地標 anchor（如長桌）通常是 blocked tile；A*（`core/pathfind.py`）會自動走到相鄰格，物品可以放在 blocked 格上。
