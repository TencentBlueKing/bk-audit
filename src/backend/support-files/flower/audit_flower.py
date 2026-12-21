import os

username = os.getenv("BKAPP_FLOWER_USERNAME", "")
password = os.getenv("BKAPP_FLOWER_PASSWARD", "")

if not username.strip() or not password.strip():
    raise SystemExit("Flower requires non-empty BKAPP_FLOWER_USERNAME and BKAPP_FLOWER_PASSWARD")

if ":" in username or not all(value.isascii() and value.isprintable() for value in (username, password)):
    raise SystemExit("Flower credentials must use printable ASCII, and the username cannot contain a colon.")


basic_auth = [f"{username}:{password}"]
