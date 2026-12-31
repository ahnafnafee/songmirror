import re


_TOKEN = re.compile(r"\{(name|author)\}")


def validate_playlist_name_template(value):
    if not isinstance(value, str):
        raise ValueError("playlist_name_template must be a string")
    value = value.strip()
    rest = _TOKEN.sub("", value)
    if "{" in rest or "}" in rest:
        raise ValueError("Only {name} and {author} are supported placeholders.")
    return value


def render_playlist_name(template, name, author):
    if not template or ("{author}" in template and not author):
        return name
    values = {"name": name, "author": author}
    return _TOKEN.sub(lambda match: values[match[1]], template).strip() or name
