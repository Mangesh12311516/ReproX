"""Never let the developer's live storage selection affect ordinary tests."""
import os

os.environ["REPROX_STORAGE_BACKEND"] = "local"
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
