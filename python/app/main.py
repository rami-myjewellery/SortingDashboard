

from fastapi import FastAPI

from app.routers import dashboard, sortingBeltAnalyser, \
    PostJobsActionToDashboard, PostGeekPutAway, PostGeekPickOrder  # import other routers as you add them


def create_app() -> FastAPI:
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from app.routers import dashboard, sortingBeltAnalyser

    ALLOWED_ORIGINS = [
        "http://127.0.0.1:5174",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "https://sorting-dashboard-web-208732756826.europe-west4.run.app",
        "https://sorting-dashboard-web-4g4vnwke7q-ez.a.run.app",
    ]

    from fastapi import Depends, Request
    from app.auth import verify_api_key

    app = FastAPI(title="Sorting Dashboard API", version="1.0.0", docs_url="/")

    @app.middleware("http")
    async def add_no_cache_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/dashboard"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*", "x-api-key", "X-API-KEY"],
    )

    app.include_router(
        dashboard.router,
        prefix="/dashboard",
        tags=["dashboard"],
        dependencies=[Depends(verify_api_key)],
    )
    app.include_router(sortingBeltAnalyser.router, prefix="/analysis", tags=["analyse-belt"])
    app.include_router(PostJobsActionToDashboard.router, prefix="/actions", tags=["sorting-actions"])
    app.include_router(PostGeekPutAway.router, prefix="/actions", tags=["put-away"])
    app.include_router(PostGeekPickOrder.router, prefix="/actions", tags=["pick-order"])
    return app


app = create_app()

if __name__ == "__main__":
    import os
    import uvicorn

    port = int(os.getenv("PORT", 5001))

    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")


