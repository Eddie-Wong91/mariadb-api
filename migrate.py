from config import get_settings
from database import Database


if __name__ == "__main__":
    Database(get_settings()).ensure_schema()
