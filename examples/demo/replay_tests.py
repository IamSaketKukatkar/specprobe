"""Regression tests written by specprobe. Each test replays one finding."""
# target: http://127.0.0.1:60306  seed: 1


def test_delete_items_itemid_undocumented_status():
    """Found by specprobe (seed 1): status 200 is not documented (documented: 204, 400, 404)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:60306/items/1', {})
    assert status != 200, "status 200 is not documented"


def test_delete_items_itemid_content_type():
    """Found by specprobe (seed 1): status 404 came back as text/html, documented: application/json"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('DELETE', 'http://127.0.0.1:60306/items/91', {})
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'DELETE', '/items/{itemId}',
        status, content_type, body,
    )
    assert not problems, problems


def test_get_items_response_schema():
    """Found by specprobe (seed 1): status 200 body breaks the schema: /items/0: property 'internal_cost' is not allowed; /items/1: property 'internal_cost' is not allowed; /items/2: property 'internal_cost' is not allowed"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/items', {})
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'GET', '/items',
        status, content_type, body,
    )
    assert not problems, problems


def test_get_items_invalid_accepted():
    """Found by specprobe (seed 1): invalid input was accepted with 200 (query parameter limit = above maximum)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/items?limit=51', {})
    assert 400 <= status < 500, f"invalid input was accepted with {status}"


def test_get_items_itemid_content_type():
    """Found by specprobe (seed 1): status 404 came back as text/html, documented: application/json"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/items/91', {})
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'GET', '/items/{itemId}',
        status, content_type, body,
    )
    assert not problems, problems


def test_get_items_itemid_response_schema():
    """Found by specprobe (seed 1): status 200 body breaks the schema: (root): property 'internal_cost' is not allowed"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/items/1', {})
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'GET', '/items/{itemId}',
        status, content_type, body,
    )
    assert not problems, problems


def test_get_items_itemid_use_after_delete():
    """Found by specprobe (seed 1): DELETE /items/{itemId} answered 200, but GET /items/{itemId} still answers 200 afterwards"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    # setup step; ids in the next URL come from this response
    send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"Hmvf8i1vKV6","price":93832.33,"quantity":8727,"category":"tool"}'.encode('utf-8'))
    # setup step; ids in the next URL come from this response
    send('DELETE', 'http://127.0.0.1:60306/items/91', {})
    status, content_type, body = send('GET', 'http://127.0.0.1:60306/items/91', {})
    assert status in (404, 410), f"deleted resource still answers {status}"


def test_get_search_response_schema():
    """Found by specprobe (seed 1): status 200 body breaks the schema: /results/0: property 'internal_cost' is not allowed; /results/1: property 'internal_cost' is not allowed; /results/2: required property 'price' is missing (+2 more)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/search?q=a', {})
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'GET', '/search',
        status, content_type, body,
    )
    assert not problems, problems


def test_get_search_invalid_accepted():
    """Found by specprobe (seed 1): invalid input was accepted with 200 (query parameter sort = value outside enum)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('GET', 'http://127.0.0.1:60306/search?q=a&sort=', {})
    assert 400 <= status < 500, f"invalid input was accepted with {status}"


def test_post_items_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (random valid input (required parts only))"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"文","price":0,"quantity":0,"category":"misc"}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_post_items_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (body: name: non-ASCII letters)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"ë","price":0,"quantity":0,"category":"part"}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_post_items_server_error_3():
    """Found by specprobe (seed 1): server answered 500 to a valid request (body: description: null)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"a","price":0,"quantity":0,"category":"part","description":null}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_post_items_response_schema():
    """Found by specprobe (seed 1): status 201 body breaks the schema: (root): required property 'price' is missing; (root): required property 'quantity' is missing"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"a","price":0,"quantity":0,"category":"part"}'.encode('utf-8'))
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'POST', '/items',
        status, content_type, body,
    )
    assert not problems, problems


def test_post_orders_invalid_accepted():
    """Found by specprobe (seed 1): invalid input was accepted with 201 (body: lines: item: quantity: below minimum)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/orders', {'Content-Type': 'application/json'}, '{"lines":[{"sku":"EUI-2084","quantity":0,"unitPrice":0}]}'.encode('utf-8'))
    assert 400 <= status < 500, f"invalid input was accepted with {status}"


def test_post_stats_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (body: only required properties)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/stats', {'Content-Type': 'application/json'}, '{"values":[]}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_put_items_itemid_server_error():
    """Found by specprobe (seed 1): server answered 500 to a valid request (path parameter itemId = minimum)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/1', {'Content-Type': 'application/json'}, '{"name":"ñ","price":0,"quantity":0,"category":"misc"}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_put_items_itemid_server_error_2():
    """Found by specprobe (seed 1): server answered 500 to a valid request (body: every property)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/1', {'Content-Type': 'application/json'}, '{"name":"a","price":0,"quantity":0,"category":"misc","description":null}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_put_items_itemid_server_error_3():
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

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/1', {'Content-Type': 'application/json'}, '{"name":"文","price":0,"quantity":0,"category":"tool"}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_put_items_itemid_server_error_4():
    """Found by specprobe (seed 1): server answered 500 to a valid request (body: name: non-ASCII letters)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/1', {'Content-Type': 'application/json'}, '{"name":"ë","price":0,"quantity":0,"category":"part"}'.encode('utf-8'))
    assert status < 500, f"server error {status}: {body[:200]!r}"


def test_put_items_itemid_content_type():
    """Found by specprobe (seed 1): status 404 came back as text/html, documented: application/json"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/119', {'Content-Type': 'application/json'}, '{"name":"HpdW5","price":71980.05,"quantity":1109,"category":"misc","tags":["bec"]}'.encode('utf-8'))
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'PUT', '/items/{itemId}',
        status, content_type, body,
    )
    assert not problems, problems


def test_put_items_itemid_response_schema():
    """Found by specprobe (seed 1): status 200 body breaks the schema: (root): required property 'price' is missing; (root): required property 'quantity' is missing"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    # setup step; ids in the next URL come from this response
    send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"Hmvf8i1vKV6","price":93832.33,"quantity":8727,"category":"tool"}'.encode('utf-8'))
    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/91', {'Content-Type': 'application/json'}, '{"name":"a","price":0,"quantity":0,"category":"misc"}'.encode('utf-8'))
    import specprobe

    problems = specprobe.check_response(
        'openapi.json', 'PUT', '/items/{itemId}',
        status, content_type, body,
    )
    assert not problems, problems


def test_post_items_valid_rejected():
    """Found by specprobe (seed 1): valid input was refused with 400 (body: name: longest allowed string)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('POST', 'http://127.0.0.1:60306/items', {'Content-Type': 'application/json'}, '{"name":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","price":0,"quantity":0,"category":"part"}'.encode('utf-8'))
    assert status not in (400, 422), f"valid input was refused with {status}"


def test_put_items_itemid_valid_rejected():
    """Found by specprobe (seed 1): valid input was refused with 400 (body: name: longest allowed string)"""
    import urllib.error
    import urllib.request

    def send(method, url, headers, data=None):
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers.get("Content-Type", ""), err.read()

    status, content_type, body = send('PUT', 'http://127.0.0.1:60306/items/1', {'Content-Type': 'application/json'}, '{"name":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","price":0,"quantity":0,"category":"misc"}'.encode('utf-8'))
    assert status not in (400, 422), f"valid input was refused with {status}"
