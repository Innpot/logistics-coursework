# Управление логистикой интернет-магазина

Стенд моделирует один магазин и один склад. Заказ включает один товар и количество. Резерв создаётся при приёме заказа. Оператор подтверждает комплектацию и передачу в доставку. Фоновый обработчик имитирует перевозчика и завершает доставку. Интерфейс показывает историю переходов.

## Локальный запуск

Нужны Docker Engine в режиме Linux-контейнеров, Docker Compose и Python 3 для сценария проверки. Выполняйте команды из корня проекта.

```sh
docker compose up -d --build
docker compose ps
python scripts/smoke.py
```

Интерфейс доступен на http://127.0.0.1:8080. Без аргументов `python scripts/smoke.py` запускает отдельный проект Compose со свободным портом и новой базой, затем удаляет тестовые контейнеры и том. Команду можно повторять. Для проверки уже запущенного одноразового стенда используйте `python scripts/smoke.py http://127.0.0.1:8080`. Этот режим изменяет остатки и требует свежей базы.

```sh
docker compose logs --tail=80 api worker
docker compose restart db
docker compose down
```

Команда down сохраняет том. Параметр -v удаляет данные, поэтому применяйте его только для очистки одноразового тестового экземпляра.

## Кластер из двух Linux-узлов

Создайте две ВМ в закрытой сети. Разрешите между ними 2377/TCP для управляющего узла, 7946/TCP и UDP, 4789/UDP. На manager выполните docker swarm init --advertise-addr IP_МЕНЕДЖЕРА. На worker выполните команду join, выведенную менеджером. Затем на manager проверьте список узлов и отметьте узел с диском базы.

```sh
docker node ls
docker node update --label-add logistics_data=true ИМЯ_УЗЛА_БАЗЫ
```

Создайте два секрета в Bash на manager. Первая строка станет паролем PostgreSQL, вторая — токеном фонового обработчика. Для рабочего стенда используйте разные случайные значения и храните их в менеджере паролей.

```bash
read -rsp 'PostgreSQL password: ' DB_PASSWORD; echo
printf '%s' "$DB_PASSWORD" | docker secret create logistics_db_password -
unset DB_PASSWORD
read -rsp 'Worker token: ' WORKER_TOKEN; echo
printf '%s' "$WORKER_TOKEN" | docker secret create logistics_worker_token -
unset WORKER_TOKEN
```

Учебная панель оператора рассчитана на закрытую сеть. Ограничьте доступ к 8081 правилами сети ВМ. У PostgreSQL один экземпляр с локальным томом на помеченном узле. Потерю этого узла покрывает восстановление из копии.

### Первый выпуск и последующие обновления

1. Создайте закрытый репозиторий GitHub и загрузите файлы проекта, включая скрытую папку .github.
2. Проверьте, что GitHub Actions разрешена публикация пакетов GHCR. Запустите workflow Logistics CI CD из main. Задание verify проверит пять контейнеров, publish соберёт и опубликует три собственных образа с тегом коммита.
3. Зарегистрируйте на manager self-hosted runner с меткой logistics-swarm. Дайте его учётной записи доступ к Docker. Используйте выделенный учебный узел и ограничьте доступ к репозиторию и ветке main.
4. Создайте переменную репозитория DEPLOY_ENABLED со значением true. Повторно запустите workflow из main. Задание deploy авторизуется в GHCR, применит stack.yaml и проверит, что внешний API отдаёт версию ожидаемого коммита.
5. На менеджере выполните команды ниже. Откройте http://IP_МЕНЕДЖЕРА:8081 и проверьте новый заказ.

```sh
docker node ls
docker stack services logistics
docker stack ps logistics --no-trunc
docker service logs --tail 50 logistics_worker
curl -fsS http://127.0.0.1:8081/api/health
```

Для ручного запуска из менеджера войдите в GHCR с правом чтения пакетов, задайте IMAGE_PREFIX=ghcr.io/владелец/репозиторий/logistics и RELEASE=полный_SHA_коммита через export. Выполните docker stack deploy --with-registry-auth --detach=false -c stack.yaml logistics. По умолчанию задание deploy использует 8081.

Для отката всего выпуска примените ту же команду с предыдущим RELEASE. Проверьте состояние задач и значение version. При изменении схемы базы совместимость отката проверяется отдельно.

## Копирование и восстановление

Команды выполняются в Bash на узле базы. Для Compose создайте архив без выделения TTY.

```sh
docker compose exec -T db pg_dump -U logistics -d logistics -Fc > logistics.dump
```

Для Swarm определите идентификатор работающего контейнера на узле базы.

```sh
db=$(docker ps -q --filter label=com.docker.swarm.service.name=logistics_db)
test -n "$db" && docker exec "$db" pg_dump -U logistics -d logistics -Fc > logistics.dump
```

Скопируйте архив за пределы узла. Для проверки восстановления создайте отдельную тестовую базу на работающем сервере Compose и загрузите архив. Проверьте счётчики и последний статус.

```sh
docker compose exec -T db createdb -U logistics logistics_restore
docker compose exec -T db pg_restore -U logistics --exit-on-error -d logistics_restore < logistics.dump
docker compose exec -T db psql -U logistics -d logistics_restore -c 'select id,status from orders order by id desc limit 5;'
```

При аварии базы сначала остановите запись, восстановите архив в чистую базу logistics на назначенном узле и проверьте данные. Затем верните API и обработчик в работу. Тестовую базу logistics_restore можно удалить после проверки.
