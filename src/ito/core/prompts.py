from jinja2 import Environment, PackageLoader, StrictUndefined

# Why: StrictUndefined makes a missing value fail instead of printing blank; autoescape is for HTML
# and would corrupt prompts.
_environment = Environment(
    loader=PackageLoader("ito", "prompts"),
    undefined=StrictUndefined,
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)


def render(name: str, **values: object) -> str:
    return _environment.get_template(name).render(**values).strip() + "\n"
