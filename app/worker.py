import json
import os
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def main():
    endpoint = os.getenv('DELIVERY_URL', 'http://api:8000/internal/deliver')
    secret = os.getenv('WORKER_TOKEN_FILE')
    token = Path(secret).read_text().strip() if secret else os.environ['WORKER_TOKEN']
    while True:
        request = Request(endpoint, method='POST', headers={'X-Worker-Token': token})
        try:
            with urlopen(request, timeout=5) as response:
                delivered = json.load(response)['delivered']
            if delivered:
                print('Доставлены заказы:', delivered, flush=True)
        except (URLError, TimeoutError, ValueError, KeyError) as error:
            print('Повтор обращения к API:', error, flush=True)
        time.sleep(2)


if __name__ == '__main__':
    main()
