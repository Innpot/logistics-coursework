import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

base = None


def send(request):
    if urlsplit(request.full_url).hostname in ('127.0.0.1', 'localhost', '::1'):
        return build_opener(ProxyHandler({})).open(request, timeout=5)
    return urlopen(request, timeout=5)


def isolated_run():
    global base
    project = 'logistics-test-' + uuid.uuid4().hex
    root = Path(__file__).resolve().parents[1]

    def compose(*args, **kwargs):
        return subprocess.run(
            ['docker', 'compose', '-p', project, '-f', 'docker-compose.yaml', *args],
            cwd=root, env=dict(os.environ, PORT='0'), check=True, **kwargs)

    try:
        compose('up', '-d', '--build')
        address = compose('port', 'gateway', '8080', stdout=subprocess.PIPE, text=True)
        base = 'http://' + address.stdout.strip()
        main()
    except Exception:
        compose('logs', '--no-color')
        raise
    finally:
        compose('down', '-v', '--rmi', 'local')


def call(path, payload=None, method='GET', expected=200):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(base + path, data=body, method=method,
                      headers={'Content-Type': 'application/json'})
    try:
        with send(request) as response:
            code, data = response.status, response.read()
    except HTTPError as error:
        code, data = error.code, error.read()
    assert code == expected, (path, code, expected, data)
    return json.loads(data) if path.startswith('/api/') else data


def stock(product_id):
    return next(product['stock'] for product in call('/api/products') if product['id'] == product_id)


def main():
    deadline = time.monotonic() + 90
    while True:
        try:
            assert call('/api/health')['status'] == 'ok'
            assert '<title>' in call('/').decode()
            break
        except (AssertionError, URLError, TimeoutError, ConnectionError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)

    assert call('/api/products')[0]['name'] == 'Коробка S'
    print('PASS 01  gateway, web and database health')
    available = stock(1)
    assert available >= 2, 'Use a fresh test database with at least 2 items of product 1'
    call('/api/orders', {'product_id': 1, 'quantity': available + 1}, 'POST', 409)
    call('/api/orders', {'product_id': 1, 'quantity': 0}, 'POST', 400)
    assert stock(1) == available
    print('PASS 02  shortage and invalid quantity leave stock intact')

    order = call('/api/orders', {'product_id': 1, 'quantity': 2}, 'POST', 201)
    assert stock(1) == available - 2
    path = '/api/orders/' + str(order['id'])
    call(path + '/ship', method='POST', expected=409)
    call(path + '/pack', method='POST')
    call(path + '/pack', method='POST', expected=409)
    call(path + '/ship', method='POST')
    call('/internal/deliver', method='POST', expected=404)
    print('PASS 03  atomic reservation, transition rules and private endpoint')

    for _ in range(20):
        states = [entry['status'] for entry in call(path + '/history')]
        if states[-1] == 'delivered':
            break
        time.sleep(1)
    assert states == ['reserved', 'packed', 'shipped', 'delivered'], states
    print('PASS 04  complete delivery history for order', order['id'])

    remaining = stock(3)
    assert remaining > 0, 'Use a fresh database for concurrency test'

    def compete(_):
        request = Request(base + '/api/orders', method='POST',
                          data=json.dumps({'product_id': 3, 'quantity': remaining}).encode(),
                          headers={'Content-Type': 'application/json'})
        try:
            with send(request) as response:
                return response.status
        except HTTPError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(compete, range(2))) == [201, 409]
    assert stock(3) == 0
    print('PASS 05  two concurrent requests cannot oversell the same stock')


if __name__ == '__main__':
    if len(sys.argv) == 1:
        isolated_run()
    else:
        base = sys.argv[1]
        main()
