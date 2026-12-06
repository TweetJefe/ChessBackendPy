"""Launch the local Docker Compose CLI."""

if __package__:
    from .compose_tools.cli import main
else:
    from compose_tools.cli import main


if __name__ == "__main__":
    main()
