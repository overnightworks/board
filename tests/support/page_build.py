"""Pages of a build, as the static adapter writes them."""


def page_of(name: str, language: str = "en") -> str:
    """A page of a build, as the static adapter writes it: one `html` tag with the language the page was built in."""
    return f'<!doctype html><html lang="{language}"><head><title>{name}</title></head><body>{name}</body></html>'
