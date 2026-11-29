# Source-only overlay: supply the immutable, already deployed queue image.
# The base must already contain deployment/requirements.txt, including curl-cffi.
ARG QUEUE_BASE
FROM ${QUEUE_BASE}
COPY api/tasks/kariera.py /app/api/tasks/kariera.py
COPY api/test_kariera.py /app/api/test_kariera.py
COPY api/test_kariera_transport.py /app/api/test_kariera_transport.py
COPY api/test_kariera_snapshot.py /app/api/test_kariera_snapshot.py
COPY api/test_kariera_translation.py /app/api/test_kariera_translation.py
COPY api/test_kariera_queue.py /app/api/test_kariera_queue.py
