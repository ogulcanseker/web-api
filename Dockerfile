# Python 3.12 slim imajı kullan
FROM python:3.12-slim

# Çalışma dizinini ayarla
WORKDIR /app

# Önce bağımlılıkları kopyala ve yükle (Docker cache için)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Uygulama kodunu kopyala
COPY main.py .

# Veritabanının saklanacağı kalıcı klasörü oluştur
RUN mkdir -p /data

# Render.com'a veritabanı yolunu bildir
ENV DATA_DIR=/data

# Portu dışa aç (Render 10000 portunu bekler)
EXPOSE 10000

# Uygulamayı başlat
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "10000"]
