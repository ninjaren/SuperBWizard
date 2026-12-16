"""
AI 接口：讓支援 MCP（Model Context Protocol）的 AI 工具（Claude Desktop、Claude Code、Cursor 等）使用 Button Wizard。

整體流程（設計見 docs/AI_INTERFACE_PLAN.md）：

    AI 工具 ──stdin/stdout（MCP）──▶ ButtonWizardCLI.exe mcp（proxy.py + protocol.py）
                                        │ 具名管道（和「同一份只開一個」用的是同一個）
                                        ▼
                                     開著的 Button Wizard（gui/ai_service.py）
                                        └─ 執行 tools.py 裡的工具

- protocol.py：MCP 的 stdio 傳輸與 JSON-RPC（自己實作，不需要官方 SDK）
- proxy.py：`mcp` 子命令；把 AI 工具的請求轉送給開著的 Button Wizard，沒開著時先啟動它
- tools.py：每個工具的定義（名稱、說明、參數格式）與處理函式；在 GUI 行程執行
- checker.py：不執行腳本、只檢查語法與拼錯的指令名稱
- guide.py：給 AI 看的寫腳本指南，以及從 REFERENCE.md 取出某一節
- paths.py：AI 接口用到的檔案位置（備份、紀錄檔、說明文件）

權限只在 GUI 行程檢查：MCP 行程只是轉送，就算有人繞過它直接連管道，也只能做 GUI 允許的事。
"""
