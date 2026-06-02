FROM python:3.10-slim

WORKDIR /app

# Copy requirements
COPY docker/api/requirements.txt /app/requirements.txt

# Install system deps
RUN apt-get update && apt-get install -y \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY . /app

EXPOSE 5000

CMD ["python", "app.py"]
