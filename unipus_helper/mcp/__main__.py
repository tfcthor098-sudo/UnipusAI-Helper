"""``python -m unipus_helper.mcp [--transport stdio|streamable-http] [--host 127.0.0.1] [--port 8765] [--config path]``

stdio 守卫必须在导入任何业务模块之前安装，所以本文件顶层只导入标准库和 stdio_guard。
"""
import argparse
import atexit
import sys

from unipus_helper.mcp import stdio_guard

LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='python -m unipus_helper.mcp', description='UnipusAI-Helper MCP Server')
    parser.add_argument('--transport', choices=('stdio', 'streamable-http'), default='stdio')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--config', default=None, help='config.json 路径（默认项目根目录的 config.json）')
    parser.add_argument('--allow-remote', action='store_true', help='允许 HTTP 绑定非本机地址（不建议）')
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.transport == 'streamable-http' and args.host not in LOOPBACK_HOSTS and not args.allow_remote:
        print('拒绝启动：HTTP 模式默认只允许绑定 127.0.0.1；确需远程访问请加 --allow-remote。', file=sys.stderr)
        return 2
    wire = stdio_guard.install() if args.transport == 'stdio' else None
    if wire is None:
        stdio_guard.redirect_stdout_only()

    import os
    from unipus_helper.app_runtime import BASE_DIR, gui_log_queue
    log_path = stdio_guard.configure_logging(os.path.join(BASE_DIR, 'logs'))
    stdio_guard.start_queue_drain(gui_log_queue)

    from unipus_helper.mcp.server import create_server, http_token, run_http, run_stdio
    from unipus_helper.mcp.session import McpSessionManager
    session = McpSessionManager(config_path=args.config)
    atexit.register(session.close)
    server = create_server(session)
    stdio_guard.SINK.emit(f'UnipusAI-Helper MCP 已启动（{args.transport}），日志：{log_path}')
    try:
        if wire is not None:
            run_stdio(server, wire)
        else:
            token = http_token()
            print(f'Streamable HTTP：http://{args.host}:{args.port}/mcp ；请求头 Authorization: Bearer {token}',
                  file=sys.stderr)
            run_http(server, args.host, args.port, token)
    except KeyboardInterrupt:
        pass
    finally:
        session.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
