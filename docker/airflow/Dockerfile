# Airflow 3 + Docker CLI.
# Thư viện crawler cần (requests, boto3, jsonschema, beautifulsoup4, lxml) đã có sẵn trong image chính thức.
# Không tự pip install lại: sẽ hạ/nâng phiên bản và phá ràng buộc của các provider đi kèm.
FROM apache/airflow:3.3.2-python3.12

# Docker CLI để task gọi `docker exec` vào container spark (chạy spark-submit ở local mode).
# Đánh đổi: mount docker.sock cho Airflow quyền điều khiển Docker trên máy — chấp nhận được
# ở môi trường dev local; production sẽ dùng SparkKubernetesOperator / EMR / Spark Connect.
COPY --from=docker:28-cli /usr/local/bin/docker /usr/local/bin/docker
