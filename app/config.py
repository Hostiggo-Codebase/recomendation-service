from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    supabase_url: str
    supabase_service_key: str
    # Verifies the session token the mobile app sends.
    supabase_jwt_secret: str = Field(min_length=16)
    # Shared with the website's server only. Never ship it inside the mobile app.
    recommendation_service_token: str = Field(min_length=32)

    db_schema: str = "hostiggo_testing_schema"
    catalog_ttl_seconds: int = 300
    anonymous_requests_per_minute: int = 120
    # New picks per viewer per window; after that they get their last picks again.
    fresh_limit: int = 20
    fresh_window_seconds: int = 600


settings = Settings()
