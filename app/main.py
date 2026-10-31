from fastapi import FastAPI

app = FastAPI(title="Ruletka")


@app.get("/health")
def health():
    return {"status": "ok"}