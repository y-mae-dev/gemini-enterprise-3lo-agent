import os

for k, v in {"LAB_PROJECT": "test", "LAB_LOCATION": "us-central1", "TARGETS": "bigquery",
             "CONTINUE_URI": "http://localhost/commit"}.items():
    os.environ.setdefault(k, v)
