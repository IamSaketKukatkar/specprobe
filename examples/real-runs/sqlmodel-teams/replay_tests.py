"""Regression tests written by specprobe. Each test replays one finding."""
# target: http://127.0.0.1:18001  seed: 1


def test_delete_heroes_hero_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter hero_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:18001/heroes/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_delete_heroes_hero_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:18001/heroes/0', {})
    assert status != 404, "status 404 is not documented"


def test_delete_teams_team_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter team_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:18001/teams/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_delete_teams_team_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:18001/teams/0', {})
    assert status != 404, "status 404 is not documented"


def test_get_heroes_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (query parameter offset = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/heroes/?offset=9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_heroes_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (query parameter limit = -(2^63) - 1)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/heroes/?limit=-9223372036854775809', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_heroes_hero_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter hero_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/heroes/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_heroes_hero_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/heroes/0', {})
    assert status != 404, "status 404 is not documented"


def test_get_teams_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (query parameter offset = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/teams/?offset=9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_teams_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (query parameter limit = -(2^63) - 1)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/teams/?limit=-9223372036854775809', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_teams_team_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter team_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/teams/9223372036854775808', {})
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_get_teams_team_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:18001/teams/0', {})
    assert status != 404, "status 404 is not documented"


def test_patch_heroes_hero_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter hero_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/heroes/9223372036854775808', {'Content-Type': 'application/json'}, '{}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_patch_heroes_hero_id_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (random valid input)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/heroes/1', {'Content-Type': 'application/json'}, '{"secret_name":null}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_patch_heroes_hero_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/heroes/0', {'Content-Type': 'application/json'}, '{}'.encode('utf-8'))
    assert status != 404, "status 404 is not documented"


def test_patch_teams_team_id_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter team_id = 2^63)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/teams/9223372036854775808', {'Content-Type': 'application/json'}, '{}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_patch_teams_team_id_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (random valid input)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/teams/1', {'Content-Type': 'application/json'}, '{"headquarters":null}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_patch_teams_team_id_undocumented_status():
    """Found by specprobe (seed 1): status 404 is not documented (documented: 200, 422)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PATCH', 'http://127.0.0.1:18001/teams/0', {'Content-Type': 'application/json'}, '{}'.encode('utf-8'))
    assert status != 404, "status 404 is not documented"


def test_post_heroes_invalid_accepted():
    """Found by specprobe (seed 1): invalid input was accepted with 200 (body: age: wrong type (boolean))"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:18001/heroes/', {'Content-Type': 'application/json'}, '{"name":"","secret_name":"","age":true}'.encode('utf-8'))
    assert 400 <= status < 500, f"invalid input was accepted with {status}"


def test_post_heroes_invalid_accepted_2():
    """Found by specprobe (seed 1): invalid input was accepted with 200 (body: team_id: wrong type (boolean))"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:18001/heroes/', {'Content-Type': 'application/json'}, '{"name":"","secret_name":"","team_id":true}'.encode('utf-8'))
    assert 400 <= status < 500, f"invalid input was accepted with {status}"
