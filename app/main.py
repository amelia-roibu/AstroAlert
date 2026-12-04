# aici integram HTTP endpoints si API layer
# adica va conecta componentele la endpoint-urile API

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from app.routers.neo import router as neo_router
from app.routers.eclipses import router as eclipses_router
from app.services.nasa_errors import NasaConfigurationError, NasaError, NasaUnavailableError

app = FastAPI( title="AstroAlert",
               description="Astronomical Event Monitoring Platform",
               version="0.1.0")

app.include_router(neo_router)
app.include_router(eclipses_router)

# serviciile NASA arunca NasaError; aici le transformam in raspunsuri HTTP
@app.exception_handler(NasaError)
async def handle_nasa_error(request: Request, error: NasaError) -> JSONResponse:
    if isinstance(error, NasaConfigurationError):
        status_code = 500  # problema de configurare a serverului
    elif isinstance(error, NasaUnavailableError):
        status_code = 503  # NASA nu poate fi contactat
    else:
        status_code = 502  # NASA a raspuns cu eroare sau cu date invalide

    return JSONResponse(status_code=status_code,
                        content={"detail": str(error)})

@app.get("/")
def home():
    return {"message": "Welcome to AstroAlert!"}

@app.get("/health")
def health_check():
    return {"status": "healthy",
            "application": "AstroAlert",
            "version": "0.1.0"}
