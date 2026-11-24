# AAP Glean triage bridge. Standard library only; no pip install needed.
FROM registry.access.redhat.com/ubi9/python-311:latest
WORKDIR /opt/app-root/src
COPY triage/ triage/
COPY triage_agent.py .
ENV PYTHONUNBUFFERED=1 TRIAGE_REPORT_DIR=/opt/app-root/reports TRIAGE_PORT=8080
USER 1001
EXPOSE 8080
ENTRYPOINT ["python3", "triage_agent.py"]
CMD ["serve"]
