def main():
    import os

    import uvicorn

    from .observe import configure
    from .tracing import warmup

    configure()
    warmup()
    uvicorn.run(
        "financial_agent.api:app",
        log_config=None,
        # Cloud Run requires all interfaces in the container. Local mode stays on loopback.
        host="0.0.0.0" if os.getenv("PROJECT_ID") else "127.0.0.1",  # nosec B104
        port=int(os.getenv("PORT", 8080)),
        access_log=False,
    )
