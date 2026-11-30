"""Shared gateway validation; never log response bodies or credentials."""
from urllib.parse import urlsplit

class GatewayUnavailable(RuntimeError):
    pass

def validate_base_url(value):
    value = value.strip().rstrip('/')
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or not parts.netloc or parts.query or parts.fragment:
        raise ValueError('Invalid gateway base URL')
    if parts.path.endswith(('/models', '/chat/completions')):
        raise ValueError('Gateway base URL must be an API base, not a models or chat endpoint; confirm gateway configuration first')
    return value + '/'

def extract_content(response):
    if getattr(response, 'code', None) in (999, '999'):
        raise GatewayUnavailable('Gateway returned code=999')
    choices = getattr(response, 'choices', None)
    if not isinstance(choices, (list, tuple)) or not choices:
        raise GatewayUnavailable('Gateway returned no choices')
    message = getattr(choices[0], 'message', None)
    content = getattr(message, 'content', None)
    if not isinstance(content, str) or not content.strip():
        raise GatewayUnavailable('Gateway returned empty or invalid content')
    return content.strip()
