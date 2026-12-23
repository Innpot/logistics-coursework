FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py worker.py schema.sql ./
RUN useradd --system --uid 10001 logistics
USER logistics
CMD ["sh", "-c", "python main.py && exec gunicorn --bind 0.0.0.0:8000 --threads 4 --access-logfile - main:app"]
