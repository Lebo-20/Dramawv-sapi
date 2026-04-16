import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Telegram Configuration
API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH", "your_api_hash")
BOT_TOKEN = os.getenv("BOT_TOKEN", "your_bot_token")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
AUTO_CHANNEL = int(os.getenv("AUTO_CHANNEL", 0))

# Dramawave API Configuration
DRAMAWAVE_BASE_URL = "https://captain.sapimu.au/dramawave"
DRAMAWAVE_TOKEN = os.getenv("DRAMAWAVE_TOKEN", "5cf419a4c7fb1c8585314b9f797bf77e7b10a705f32c91aac65b901559780e12")

# Database Configuration (PostgreSQL)
DATABASE_URL = os.getenv("DATABASE_URL")

# Video Processing Settings
MAX_WORKERS = 5  # Increased for better multi-user concurrency
TEMP_DIR = os.path.join(os.getcwd(), "temp")
OUTPUT_DIR = os.path.join(os.getcwd(), "output")

# FFmpeg Stylings
SUBTITLE_STYLE = (
    "FontName=Standard Symbols PS,FontSize=10,Bold=1,PrimaryColour=&H00FFFFFF,"
    "OutlineColour=&H00000000,BorderStyle=1,Outline=1,Shadow=0,"
    "Alignment=2,MarginV=90"
)

# Logging
LOG_FILE = "bot.log"
