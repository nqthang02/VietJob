"""Gold star schema -> các mart tổng hợp sẵn cho dashboard.

Mart = bảng nhỏ, đã join và aggregate sẵn theo đúng câu hỏi nghiệp vụ, giúp:
- dashboard truy vấn nhanh và đơn giản (không phải join 4-5 bảng mỗi lần load);
- logic tính toán (median lương, xếp hạng...) nằm một chỗ, có version trong git,
  thay vì rải rác trong cấu hình từng biểu đồ.

Chỉ tính trên tin đang tuyển (is_active), trừ mart_daily_postings.

Chạy: spark-submit spark_jobs/gold/build_marts.py --date 2026-11-30
"""

from spark_jobs.common.spark import get_spark, parse_args

# Lương trung vị chỉ có ý nghĩa khi đủ mẫu; ít hơn ngưỡng này -> NULL
MIN_SALARY_SAMPLES = 3

MARTS = {
    "mart_overview": """
        SELECT
            DATE '{as_of}'                                          AS as_of_date,
            count_if(f.is_active)                                   AS active_jobs,
            -- Cùng một tin đăng trên nhiều trang chỉ tính một lần
            count(DISTINCT CASE WHEN f.is_active THEN f.canonical_job_key END) AS unique_active_jobs,
            count(DISTINCT CASE WHEN f.is_active THEN f.source END)  AS active_sources,
            count(*)                                                AS total_jobs,
            count(DISTINCT CASE WHEN f.is_active THEN f.company_key END) AS companies_hiring,
            count_if(f.is_active AND f.salary_mid_vnd IS NOT NULL)  AS jobs_with_salary,
            round(100.0 * count_if(f.is_active AND f.salary_mid_vnd IS NOT NULL)
                  / nullif(count_if(f.is_active), 0), 1)            AS pct_with_salary,
            percentile_approx(CASE WHEN f.is_active THEN f.salary_mid_vnd END, 0.5) AS median_salary_vnd
        FROM gold.fact_job_posting f
    """,
    "mart_skill_demand": """
        SELECT
            s.skill_name,
            count(*)                                    AS active_jobs,
            count(f.salary_mid_vnd)                     AS jobs_with_salary,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.5) END AS median_salary_vnd,
            row_number() OVER (ORDER BY count(*) DESC, s.skill_name) AS demand_rank
        FROM gold.fact_job_posting f
        JOIN gold.bridge_job_skill b ON b.job_key = f.job_key
        JOIN gold.dim_skill s        ON s.skill_key = b.skill_key
        WHERE f.is_active
        GROUP BY s.skill_name
    """,
    "mart_location_demand": """
        SELECT
            l.city,
            count(*)                                                   AS active_jobs,
            count_if(f.job_level IN ('Intern', 'Fresher'))             AS entry_level_jobs,
            count(f.salary_mid_vnd)                                    AS jobs_with_salary,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.5) END     AS median_salary_vnd,
            row_number() OVER (ORDER BY count(*) DESC, l.city)         AS demand_rank
        FROM gold.fact_job_posting f
        JOIN gold.bridge_job_location b ON b.job_key = f.job_key
        JOIN gold.dim_location l        ON l.location_key = b.location_key
        WHERE f.is_active
        GROUP BY l.city
    """,
    "mart_salary_by_level": """
        SELECT
            f.job_level,
            CASE f.job_level WHEN 'Intern' THEN 1 WHEN 'Fresher' THEN 2 WHEN 'Experienced' THEN 3
                             WHEN 'Manager' THEN 4 WHEN 'Director' THEN 5 ELSE 9 END AS level_order,
            count(*)                                         AS active_jobs,
            count(f.salary_mid_vnd)                          AS jobs_with_salary,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.25) END AS p25_salary_vnd,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.5) END  AS median_salary_vnd,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.75) END AS p75_salary_vnd
        FROM gold.fact_job_posting f
        WHERE f.is_active AND f.job_level IS NOT NULL
        GROUP BY f.job_level
    """,
    # Chỉ gồm nguồn có thông tin nhóm nghề (CareerViet, CareerLink không có -> bỏ qua, không gom vào "Khác"
    # vì sẽ tạo một nhóm lớn giả tạo)
    "mart_job_function": """
        SELECT
            f.job_function,
            count(*)                                         AS active_jobs,
            count(f.salary_mid_vnd)                          AS jobs_with_salary,
            CASE WHEN count(f.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(f.salary_mid_vnd, 0.5) END AS median_salary_vnd
        FROM gold.fact_job_posting f
        WHERE f.is_active AND f.job_function IS NOT NULL
        GROUP BY f.job_function
    """,
    "mart_source_overview": """
        WITH active AS (
            SELECT * FROM gold.fact_job_posting WHERE is_active
        ),
        multi_source AS (
            SELECT canonical_job_key FROM active GROUP BY canonical_job_key HAVING count(DISTINCT source) > 1
        )
        SELECT
            a.source,
            count(*)                                                   AS active_jobs,
            count(a.salary_mid_vnd)                                    AS jobs_with_salary,
            round(100.0 * count(a.salary_mid_vnd) / count(*), 1)       AS pct_with_salary,
            count_if(a.skill_count > 0)                                AS jobs_with_skills,
            count_if(m.canonical_job_key IS NOT NULL)                  AS also_on_other_sources,
            CASE WHEN count(a.salary_mid_vnd) >= {min_samples}
                 THEN percentile_approx(a.salary_mid_vnd, 0.5) END     AS median_salary_vnd
        FROM active a
        LEFT JOIN multi_source m ON m.canonical_job_key = a.canonical_job_key
        GROUP BY a.source
    """,
    "mart_top_companies": """
        SELECT
            c.company_name,
            c.company_size,
            count(*)                                          AS active_jobs,
            row_number() OVER (ORDER BY count(*) DESC, c.company_name) AS demand_rank
        FROM gold.fact_job_posting f
        JOIN gold.dim_company c ON c.company_key = f.company_key
        WHERE f.is_active
        GROUP BY c.company_name, c.company_size
    """,
    "mart_daily_postings": """
        SELECT
            d.date                                            AS posting_date,
            f.source,
            count(*)                                          AS jobs_posted
        FROM gold.fact_job_posting f
        JOIN gold.dim_date d ON d.date_key = f.posted_date_key
        GROUP BY d.date, f.source
    """,
}


def main() -> None:
    args = parse_args("Gold star schema -> marts", with_source=False)
    spark = get_spark("gold-marts")
    for name, sql in MARTS.items():
        df = spark.sql(sql.format(as_of=args.date.isoformat(), min_samples=MIN_SALARY_SAMPLES))
        df.writeTo(f"gold.{name}").using("iceberg").createOrReplace()
        print(f"[marts] gold.{name}: {spark.table(f'gold.{name}').count()} dòng")
    spark.stop()


if __name__ == "__main__":
    main()
