"""Console entry point for local PDF batches."""

if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    from core.batch_cli import main

    raise SystemExit(main())
