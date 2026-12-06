import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2] #reposcope wala folder 2 means one for reposcope ke peeche one for backend se peeche
load_dotenv(ROOT_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing from the root .env")

# Render and hosted Postgres providers commonly expose the generic
# ``postgresql://`` form. This project installs psycopg v3, so normalize the
# driver before SQLAlchemy creates an engine instead of falling through to the
# unavailable psycopg2 dialect.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgres://"):]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgresql://"):]
