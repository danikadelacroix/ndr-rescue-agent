import os

# Switch the eval endpoints on before any test imports the app.
os.environ["EVAL_HOOKS_ENABLED"] = "1"
