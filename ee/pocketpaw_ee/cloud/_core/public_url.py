# Public base URL for ee code: re-exports the OSS core accessor so OSS and ee read
# ``POCKETPAW_PUBLIC_BASE_URL`` through one function (see ``pocketpaw.public_url``).

from pocketpaw.public_url import DEFAULT_PUBLIC_BASE_URL, public_base_url

__all__ = ["DEFAULT_PUBLIC_BASE_URL", "public_base_url"]
