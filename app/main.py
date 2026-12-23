import hmac
import os
from pathlib import Path

import psycopg
from flask import Flask, jsonify, request
from psycopg.rows import dict_row

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 4096


def setting(name):
    file = os.environ.get(name + '_FILE')
    return Path(file).read_text(encoding='utf-8').strip() if file else os.environ[name]


def database():
    return psycopg.connect(
        host=os.environ.get('DB_HOST', 'db'), dbname='logistics', user='logistics',
        password=setting('DB_PASSWORD'), connect_timeout=4, row_factory=dict_row,
    )


def initialize():
    with database() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(19752)")
        connection.execute(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))


@app.errorhandler(psycopg.OperationalError)
def database_unavailable(_error):
    return {'error': 'База данных временно недоступна'}, 503


@app.get('/api/health')
def health():
    with database() as connection:
        connection.execute('SELECT id FROM products LIMIT 1')
    return {'status': 'ok', 'version': os.environ.get('RELEASE', 'local')}


@app.get('/api/products')
def products():
    with database() as connection:
        rows = connection.execute('SELECT * FROM products ORDER BY id').fetchall()
    return jsonify(rows)


@app.get('/api/orders')
def orders():
    with database() as connection:
        rows = connection.execute(
            'SELECT o.id, p.name, o.quantity, o.status, o.changed_at FROM orders o '
            'JOIN products p ON o.product_id=p.id ORDER BY o.id DESC LIMIT 50'
        ).fetchall()
    return jsonify(rows)


@app.get('/api/orders/<int:order_id>/history')
def history(order_id):
    if order_id > 9223372036854775807:
        return {'error': 'Заказ не найден'}, 404
    with database() as connection:
        rows = connection.execute(
            'SELECT status, recorded_at FROM history WHERE order_id=%s ORDER BY id',
            (order_id,),
        ).fetchall()
    return jsonify(rows) if rows else ({'error': 'Заказ не найден'}, 404)


@app.post('/api/orders')
def reserve():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return {'error': 'Ожидается объект JSON'}, 400
    product = payload.get('product_id')
    quantity = payload.get('quantity')
    if (type(product) is not int or not 1 <= product <= 2147483647
            or type(quantity) is not int or not 1 <= quantity <= 1000):
        return {'error': 'Проверьте товар и количество от 1 до 1000'}, 400
    with database() as connection:
        reserved = connection.execute(
            'UPDATE products SET stock=stock-%s WHERE id=%s AND stock >= %s RETURNING id',
            (quantity, product, quantity),
        ).fetchone()
        if not reserved:
            exists = connection.execute('SELECT id FROM products WHERE id=%s', (product,)).fetchone()
            if not exists:
                return {'error': 'Товар не найден'}, 404
            return {'error': 'Недостаточно товара для резервирования'}, 409
        order = connection.execute(
            "INSERT INTO orders (product_id, quantity, status) VALUES (%s,%s,'reserved') "
            'RETURNING id, status', (product, quantity),
        ).fetchone()
        connection.execute("INSERT INTO history (order_id,status) VALUES (%s,'reserved')", (order['id'],))
    return order, 201


@app.post('/api/orders/<int:order_id>/<action>')
def transition(order_id, action):
    transitions = {'pack': ('reserved', 'packed'), 'ship': ('packed', 'shipped')}
    if action not in transitions or order_id > 9223372036854775807:
        return {'error': 'Действие или заказ не найдены'}, 404
    previous, current = transitions[action]
    with database() as connection:
        row = connection.execute(
            'UPDATE orders SET status=%s, changed_at=now() WHERE id=%s AND status=%s RETURNING id',
            (current, order_id, previous),
        ).fetchone()
        if not row:
            exists = connection.execute('SELECT id FROM orders WHERE id=%s', (order_id,)).fetchone()
            return ({'error': 'Недопустимый переход'}, 409) if exists else ({'error': 'Заказ не найден'}, 404)
        connection.execute('INSERT INTO history (order_id,status) VALUES (%s,%s)', (order_id, current))
    return {'id': order_id, 'status': current}


@app.post('/internal/deliver')
def deliver():
    token = request.headers.get('X-Worker-Token', '')
    if not hmac.compare_digest(token.encode(), setting('WORKER_TOKEN').encode()):
        return {'error': 'Доступ запрещён'}, 403
    with database() as connection:
        rows = connection.execute(
            "WITH batch AS (SELECT id FROM orders WHERE status='shipped' "
            "AND changed_at <= now() - interval '5 seconds' ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED), "
            "updated AS (UPDATE orders o SET status='delivered', changed_at=now() FROM batch "
            "WHERE o.id=batch.id RETURNING o.id) "
            "INSERT INTO history (order_id,status) SELECT id,'delivered' FROM updated RETURNING order_id"
        ).fetchall()
    return {'delivered': [row['order_id'] for row in rows]}


if __name__ == '__main__':
    initialize()
