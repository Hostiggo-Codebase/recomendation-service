import os

os.environ.update(
    SUPABASE_URL="https://example.invalid", SUPABASE_SERVICE_KEY="k",
    SUPABASE_JWT_SECRET="j" * 40, RECOMMENDATION_SERVICE_TOKEN="t" * 40,
)
