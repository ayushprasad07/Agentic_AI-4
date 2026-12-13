FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY dashboard/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY dashboard/app.py .
COPY dashboard/.streamlit ./.streamlit
COPY dashboard/static ./static
EXPOSE 8501
# hosting platforms set $PORT; otherwise 8501
CMD ["sh", "-c", "streamlit run app.py --server.address=0.0.0.0 --server.port=${PORT:-8501}"]
