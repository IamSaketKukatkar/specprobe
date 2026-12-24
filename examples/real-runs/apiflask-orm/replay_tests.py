"""Regression tests written by specprobe. Each test replays one finding."""
# target: http://127.0.0.1:18003  seed: 1


def test_delete_pets_pet_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter pet_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:18003/pets/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_pets_pet_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter pet_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18003/pets/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_patch_pets_pet_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter pet_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18003/pets/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_post_pets_valid_rejected():
    """Found by specprobe (seed 1): valid input was refused with 422 (random valid input (required parts only))"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:18003/pets', {})
    assert status not in (400, 422), f"valid input was refused with {status}"
