# hpa-web:1.1 (revision 2): hpa-web:1.0 with the revised app.py, which adds
# /io, /mem and STARTUP_DELAY_S; /work is unchanged. Building on top of 1.0
# keeps the Python runtime, libraries and server settings byte-identical, so
# the two images differ only in the application code.
#   docker build -t hpa-web:1.1 -f app/Dockerfile.r2 app
FROM hpa-web:1.0
COPY app.py .
