from argparse import ArgumentParser


def main() -> None:
    parser = ArgumentParser(
        prog="python -m ai_agent",
        description="Каркас ИИ-агента.",
    )
    parser.parse_args()
    parser.print_help()


if __name__ == "__main__":
    main()
