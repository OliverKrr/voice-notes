"""Settings, read once from the environment."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    # Bearer token the watch app sends with every upload.
    upload_token: str
    # Header value the reverse proxy in front of the web page adds; requests without it get 403.
    proxy_secret: str
    proxy_header: str
    # Shown on the settings page so the watch app can be pointed at it.
    public_upload_url: str
    # Public URL under which /static is reachable without the proxy's login (the web app
    # manifest and icons, which Chrome fetches without cookies). Empty: no install support.
    public_static_url: str
    # Where the proxy serves the page: the installed app's start URL and scope.
    page_url: str
    stt_url: str
    stt_key: str
    stt_model: str
    # Empty lets the model detect the language.
    stt_language: str
    timezone: str

    @classmethod
    def from_env(cls) -> "Config":
        env = os.environ
        return cls(
            data_dir=Path(env.get("NOTES_DATA_DIR", "/data")),
            upload_token=env["NOTES_UPLOAD_TOKEN"],
            proxy_secret=env["NOTES_PROXY_SECRET"],
            proxy_header=env.get("NOTES_PROXY_HEADER", "X-Notes-Proxy-Secret"),
            public_upload_url=env.get("NOTES_PUBLIC_UPLOAD_URL", ""),
            public_static_url=env.get("NOTES_PUBLIC_STATIC_URL", "").rstrip("/"),
            page_url=env.get("NOTES_PAGE_URL", "/"),
            stt_url=env.get("NOTES_STT_URL", "https://api.scaleway.ai/v1").rstrip("/"),
            stt_key=env.get("NOTES_STT_KEY", ""),
            stt_model=env.get("NOTES_STT_MODEL", "whisper-large-v3"),
            stt_language=env.get("NOTES_STT_LANGUAGE", "de"),
            timezone=env.get("NOTES_TIMEZONE", "Europe/Berlin"),
        )
