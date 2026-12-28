# aici integram HTTP endpoints si API layer
# adica va conecta componentele la endpoint-urile API

import logging

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.core import config
from app.core.cors import enable_cors
from app.database.connection import get_db
from app.routers.neo import router as neo_router
from app.routers.eclipses import router as eclipses_router
from app.routers.meteor_showers import router as meteor_showers_router
from app.routers.solar_flares import router as solar_flares_router
from app.routers.cmes import router as cmes_router
from app.routers.me import router as me_router
from app.routers.admin import router as admin_router
from app.routers.subscriptions import router as subscriptions_router
from app.routers.admin_subscriptions import router as admin_subscriptions_router
from app.routers.unsubscribe import router as unsubscribe_router

logger = logging.getLogger(__name__)

app = FastAPI( title="AstroAlert",
               description="Astronomical Event Monitoring Platform",
               version="0.1.0")

enable_cors(app, config.WEB_ORIGIN)

app.include_router(neo_router)
app.include_router(eclipses_router)
app.include_router(meteor_showers_router)
app.include_router(solar_flares_router)
app.include_router(cmes_router)
app.include_router(me_router)
app.include_router(admin_router)
app.include_router(subscriptions_router)
app.include_router(admin_subscriptions_router)
app.include_router(unsubscribe_router)

# importul este in interiorul conditiei: in afara modului de dezvoltare codul care
# emite token-uri nici nu se incarca
if config.APP_ENV == "development":
    from app.dev_identity.router import router as dev_identity_router
    app.include_router(dev_identity_router)

@app.get("/")
def home():
    return {"message": "Welcome to AstroAlert!"}

@app.get("/health")
def health_check():
    return {"status": "healthy",
            "application": "AstroAlert",
            "version": "0.1.0"}

# /health spune doar ca API-ul a pornit; /health/ready verifica si baza de date
@app.get("/health/ready", responses={503: {"description": "The database is not available"}})
def readiness_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.exception("Readiness check failed")
        raise HTTPException(status_code=503,
                            detail="Database is not available") from error
    return {"status": "ready"}
