import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    
    # Database configuration
    DB_HOST = os.getenv("DB_HOST", "localhost")
    DB_PORT = int(os.getenv("DB_PORT", 5432))
    DB_NAME = os.getenv("DB_NAME", "photoforgebot")
    DB_USER = os.getenv("DB_USER", "postgres")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "postgres")
    
    # For SQLite (development)
    SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH", "storage/database.db")
    
    # Payment configuration
    CRYPTO_PAYMENT_NETWORK = os.getenv("CRYPTO_PAYMENT_NETWORK", "bitcoin")
    CRYPTO_PAYMENT_ADDRESS = os.getenv("CRYPTO_PAYMENT_ADDRESS", "your_crypto_address")
    
    # Preview settings
    PREVIEW_WIDTH = int(os.getenv("PREVIEW_WIDTH", 640))
    PREVIEW_HEIGHT = int(os.getenv("PREVIEW_HEIGHT", 480))
    WATERMARK_TEXT = os.getenv("WATERMARK_TEXT", "PhotoForgeBot")
    WATERMARK_OPACITY = float(os.getenv("WATERMARK_OPACITY", 0.5))
    
    # Storage paths
    STORAGE_DIR = os.getenv("STORAGE_DIR", "storage/")
    ORIGINAL_IMAGES_DIR = os.getenv("ORIGINAL_IMAGES_DIR", "original/")
    PREVIEW_IMAGES_DIR = os.getenv("PREVIEW_IMAGES_DIR", "preview/")
    
    # Admin IDs (comma separated)
    ADMIN_IDS = [int(id.strip()) for id in os.getenv("ADMIN_IDS", "123456789").split(",")]
    
    # Debug mode
    DEBUG = os.getenv("DEBUG", "True") == "True"
    
    # Session secret key for encryption
    SECRET_KEY = os.getenv("SECRET_KEY", "your_secret_key_here")
    
    # Browser automation settings
    BROWSER_TIMEOUT = int(os.getenv("BROWSER_TIMEOUT", 60))
    BROWSER_HEADLESS = os.getenv("BROWSER_HEADLESS", "True") == "True"