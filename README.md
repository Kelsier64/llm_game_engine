# llm-game-engine

LLM 驅動的高自由度文字世界模擬引擎。核心哲學：**LLM 提案，引擎裁決**。

玩家和 NPC 都能用自由文字做任何事（「把劍插在地上當路標」），LLM 把意圖轉成
結構化的效果提案，確定性核心驗證後才寫入 append-only 事件日誌。自由度來自
「不列舉動作」，一致性來自「LLM 永遠不直接改狀態」。

## 快速開始

```bash
uv sync
cp .env.example .env   # 填入 Azure OpenAI endpoint 與 key
uv run python -m engine.io.cli scenarios/demo.yaml
```

測試（不需要 API key）：

```bash
uv run pytest
```

內建場景（`scenarios/`）：

| 場景 | 主題 |
|---|---|
| `demo.yaml` | 森林戰鬥、巡邏 NPC、死亡 |
| `tavern.yaml` | 多 NPC 群像、金幣交易、偷竊偵測 |
| `manor.yaml` | 容器探索、鑰匙／上鎖不對稱、守衛 NPC |
| `dockyard.yaml` | 深夜走私：上鎖保險箱＋鑰匙、賄款、潛行／目擊動態 |

## 架構

完整架構文件（英文）見 [`docs/architecture.md`](docs/architecture.md)。

```
自由文字意圖 ──► Proposer(LLM) ──► list[Effect] 提案
                                    │
                     Validator ◄────┘  規則檢查；Custom 效果過小模型合理性審查
                        │ 駁回 → 理由回饋 Proposer 重試（上限 2 次）
                        ▼ 通過
                 移動展開（A* 尋路，確定性）
                        ▼
                 Committer ──► WorldState + append-only 事件日誌
                        ▼
                 Narrator(LLM) ──► 給玩家的敘事文字
```

### 關鍵設計決策

1. **事件日誌是唯一正典**。`WorldState` 只是日誌的投影；存檔 = 日誌（SQLite），
   讀檔 = 重放。未來 2D 渲染器消費同一條事件流來播動畫。
2. **效果代數是封閉集合 + 一個逃生口**。八種效果
   （move_to / transfer / set_prop / modify_num / create_entity / destroy / speak / custom）
   涵蓋絕大多數行動；`custom` 附自然語言描述，由小模型審查合理性——
   自由度的閥門集中在這一處。
3. **玩家與 NPC 共用解析管線**。玩家只是意圖來自鍵盤的 agent。
4. **兩層空間模型**。LLM 只推理語意層（地點、出口、地標）；引擎管幾何層
   （每個地點一張 tile 網格，A* 尋路）。2D 化時不需要動任何 AI 邏輯。
5. **事件驅動時間**。無全域 tick，世界只推進到下一個排程喚醒點。
6. **每層獨立可測**。`core/` 零 LLM 依賴；管線測試用 Pydantic AI 的
   `TestModel`/`FunctionModel`；真模型只在手動驗收出現。

### 套件結構

| 路徑 | 內容 |
|---|---|
| `src/engine/core/` | 確定性核心：實體、空間、尋路、效果、事件日誌、世界狀態、時鐘 |
| `src/engine/resolve/` | 意圖解析管線：視角渲染、移動展開、propose→validate→commit→narrate |
| `src/engine/llm/` | Pydantic AI agents：Azure 三檔模型工廠、prompts、輸出 schemas |
| `src/engine/agents/` | NPC 心智：感知、三層記憶＋檢索、決策、導演（Phase 3+） |
| `src/engine/api.py` | 無頭引擎介面：`submit_intent()` + 事件流訂閱（未來 2D 前端接點） |
| `src/engine/io/` | 場景 YAML 載入、SQLite 持久化、CLI |

## 模型設定

`.env` 支援三檔 deployment（沒填的檔次回退到 MEDIUM）：

```
AZURE_DEPLOYMENT_LARGE=gpt-4o      # 導演、關鍵場景
AZURE_DEPLOYMENT_MEDIUM=gpt-4o     # 提案器、敘事者
AZURE_DEPLOYMENT_SMALL=gpt-4o-mini # 合理性審查、例行 NPC 決策
```
