"""把 UnipusAI-Helper 作为 MCP Server 对外提供能力（方案见 docs/plans/2026-12-17_mcp-server-integration.md）。

入口：``python -m unipus_helper.mcp``。本包顶层不导入 PySide6、whisper、torch 和 ucampus_bot，
保证 MCP 客户端握手时冷启动足够快；需要浏览器的部分在调用工具时才懒加载。
"""
