import argparse

from .server import serve


def main():
    parser = argparse.ArgumentParser(prog="budgy", description="Run Budgy.")
    parser.add_argument("--demo", action="store_true",
                        help="run on made-up data instead of your own")
    parser.add_argument("--host", default="127.0.0.1",
                        help="address to listen on (use 0.0.0.0 to reach it from your phone over Tailscale)")
    parser.add_argument("--port", type=int, default=None,
                        help="default 8765, or 8766 with --demo so both can run together")
    parser.add_argument("--open", action="store_true",
                        help="also open the page in your browser; if Budgy already runs, only that (for a menu icon)")
    args = parser.parse_args()
    serve(args.host, args.port or (8766 if args.demo else 8765), demo=args.demo,
          browser=args.open)


if __name__ == "__main__":
    main()
