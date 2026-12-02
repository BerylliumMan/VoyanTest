"""CLI entry point for VoyanTest Agent."""
import sys
import argparse
import logging
import asyncio
import uuid
from agent.client_core import AgentClient

logger = logging.getLogger("agent.client")


def main():
    import argparse

    # Check if running as packaged exe with no args → interactive mode
    is_frozen = getattr(sys, 'frozen', False)

    if is_frozen and len(sys.argv) == 1:
        # Packaged with no args → interactive mode
        print("=" * 50)
        print("  VoyanTest Agent Client")
        print("=" * 50)
        print()
        server = input("Server URL (e.g. ws://192.168.1.100:8002): ").strip()
        if not server:
            server = "ws://localhost:8002"
        if not server.startswith("ws://") and not server.startswith("wss://"):
            server = "ws://" + server
        name_input = input("Agent name (leave empty for auto-generated): ").strip()
        name = name_input or None
        headless_input = input("Use headless mode? (y/N): ").strip().lower()
        headless = headless_input in ("y", "yes")
        username_input = input("Username (leave empty to skip auth): ").strip()
        password_input = input("Password (leave empty to skip auth): ").strip()
        print()
        print(f"Server: {server}")
        print(f"Name: {name or '(auto-generated)'}")
        print(f"Headless: {'yes' if headless else 'no'}")
        if username_input:
            print(f"User: {username_input}")
        print("-" * 50)
        print("Connecting...")
        print()
        args = argparse.Namespace(
            server=server,
            name=name,
            headless=headless,
            username=username_input or None,
            password=password_input or None,
            check_update=False,
            apply_update=False,
            instances=1,
            labels=[],
        )
    else:
        parser = argparse.ArgumentParser(description="VoyanTest Agent Client")
        parser.add_argument("--server", required=not is_frozen, help="Server URL (e.g. ws://192.168.1.100:8002)")
        parser.add_argument("--name", help="Agent name (default: auto-generated)")
        parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
        parser.add_argument("--username", help="Username for server authentication")
        parser.add_argument("--password", help="Password for server authentication")
        parser.add_argument("--instances", type=int, default=1, help="浏览器实例数（1-8，默认 1）")
        parser.add_argument("--label", action="append", default=[], dest="labels", help="节点标签，可重复，如 --label gpu")
        parser.add_argument("--check-update", action="store_true", help="启动前检查客户端更新")
        parser.add_argument("--apply-update", action="store_true", help="下载并应用最新客户端更新")
        args = parser.parse_args()

        # Unpackaged and no server arg → interactive mode
        if not args.server:
            print("=" * 50)
            print("  VoyanTest Agent Client")
            print("=" * 50)
            print()
            server = input("Server URL (e.g. ws://192.168.1.100:8002): ").strip()
            if not server:
                server = "ws://localhost:8002"
            if not server.startswith("ws://") and not server.startswith("wss://"):
                server = "ws://" + server
            args.server = server
            name_input = input("Agent name (leave empty for auto-generated): ").strip()
            args.name = name_input or None
            headless_input = input("Use headless mode? (y/N): ").strip().lower()
            args.headless = headless_input in ("y", "yes")
            username_input = input("Username (leave empty to skip auth): ").strip()
            args.username = username_input or None
            password_input = input("Password (leave empty to skip auth): ").strip()
            args.password = password_input or None
            print()
            print(f"Server: {args.server}")
            print(f"Name: {args.name or '(auto-generated)'}")
            print(f"Headless: {'yes' if args.headless else 'no'}")
            if args.username:
                print(f"User: {args.username}")
            print("-" * 50)
            print("Connecting...")
            print()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    )

    # 074：可选自升级（默认关闭；--check-update / --apply-update 显式触发）
    if getattr(args, "check_update", False) or getattr(args, "apply_update", False):
        try:
            from agent.updater import apply_staged_update, check_for_update, download_and_stage

            info = check_for_update(args.server)
            if info.get("available"):
                logger.info(
                    "发现新版本 %s（当前 %s）",
                    info.get("remote_version"), info.get("local_version"),
                )
                if getattr(args, "apply_update", False):
                    staged = download_and_stage(info)
                    apply_staged_update(staged["version"])
                    logger.info("客户端已更新到 %s，请重启客户端", staged["version"])
            else:
                logger.info("客户端已是最新或未启用更新: %s", info.get("reason") or info.get("local_version"))
        except Exception as exc:  # noqa: BLE001 - 更新失败不阻断启动
            logger.warning("客户端更新检查失败: %s", exc)

    instances = max(1, min(8, int(getattr(args, "instances", 1) or 1)))
    labels = list(getattr(args, "labels", None) or [])
    if instances > 1 and not args.name:
        args.name = f"Agent-{uuid.uuid4().hex[:8]}"

    clients = [
        AgentClient(
            args.server,
            f"{args.name}-{i + 1}" if instances > 1 else args.name,
            headless=args.headless,
            username=args.username,
            password=args.password,
            labels=labels,
            node_name=args.name or "",
            instance_index=i,
            instance_count=instances,
        )
        for i in range(instances)
    ]
    logger.info("启动 %d 个浏览器实例%s", instances, f"（节点 {args.name}）" if instances > 1 else "")

    async def _run_all():
        await asyncio.gather(*(a.run_forever() for a in clients))

    try:
        asyncio.run(_run_all())
    except KeyboardInterrupt:
        logger.info("Agent stopped by user")


if __name__ == "__main__":
    main()
