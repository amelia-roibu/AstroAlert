# aici integram HTTP endpoints si API layer
# adica va conecta componentele la endpoint-urile API

from fastapi import FastAPI
from app.routers.neo import router as neo_router
from app.routers.eclipses import router as eclipses_router
from app.routers.meteor_showers import router as meteor_showers_router
from app.routers.solar_flares import router as solar_flares_router
from app.routers.cmes import router as cmes_router

app = FastAPI( title="AstroAlert",
               description="Astronomical Event Monitoring Platform",
               version="0.1.0")

app.include_router(neo_router)
app.include_router(eclipses_router)
app.include_router(meteor_showers_router)
app.include_router(solar_flares_router)
app.include_router(cmes_router)

@app.get("/")
def home():
    return {"message": "Welcome to AstroAlert!"}

@app.get("/health")
def health_check():
    return {"status": "healthy",
            "application": "AstroAlert",
            "version": "0.1.0"}
