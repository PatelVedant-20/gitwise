from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="GitWise API")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
