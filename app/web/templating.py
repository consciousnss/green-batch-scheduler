from pathlib import Path

from fastapi.templating import Jinja2Templates

# Автоэкранирование Jinja2 включено по умолчанию для .html (требование безопасности R20).
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
