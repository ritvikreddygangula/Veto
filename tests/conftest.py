import os

from hypothesis import settings

# dev: quick local runs. ci: what CI runs (spec section 17 asks for at least 2000).
# long: occasional deep run, HYPOTHESIS_PROFILE=long make test.
settings.register_profile("dev", max_examples=200, deadline=None)
settings.register_profile("ci", max_examples=2000, deadline=None)
settings.register_profile("long", max_examples=20000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
