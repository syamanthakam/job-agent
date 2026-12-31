"""Resume-to-job keyword check, the way applicant-tracking systems scan resumes.

Finds the skills a job asks for, checks which ones the tailored resume mentions, and splits
the missing ones into: in your facts (safe to add) and not in your facts (real gaps: never added).
"""
from __future__ import annotations

import re

SKILLS = [
    # languages
    "Python", "Java", "JavaScript", "TypeScript", "C++", "C#", "C", "Go", "Golang", "Rust", "Ruby", "PHP", "Swift",
    "Kotlin", "Scala", "R", "SQL", "Bash", "PowerShell", "Shell scripting", "HTML", "CSS", "MATLAB", "Solidity",
    # web and frameworks
    "React", "Angular", "Vue", "Next.js", "Node.js", "Express", "Django", "Flask", "FastAPI", "Spring", "Spring Boot",
    ".NET", "ASP.NET", "GraphQL", "REST", "REST APIs", "gRPC", "Microservices", "JUnit", "pytest",
    # data and ML
    "Pandas", "NumPy", "scikit-learn", "TensorFlow", "PyTorch", "Machine Learning", "NLP", "LLM", "Spark", "Hadoop",
    "Airflow", "Kafka", "ETL", "Data pipelines", "Tableau", "Power BI", "Excel", "Statistics",
    # databases
    "PostgreSQL", "MySQL", "MongoDB", "Redis", "DynamoDB", "Elasticsearch", "Snowflake", "SQLite", "Query optimization",
    # cloud and devops
    "AWS", "Azure", "GCP", "Google Cloud", "Lambda", "S3", "EC2", "RDS", "Docker", "Kubernetes", "Terraform",
    "Ansible", "Jenkins", "GitHub Actions", "CI/CD", "Git", "Linux", "Unix", "Infrastructure as Code", "DevOps",
    "Serverless", "Monitoring", "Prometheus", "Grafana",
    # systems
    "Distributed systems", "Distributed computing", "Embedded", "Firmware", "ESP32", "Operating systems",
    "Networking", "TCP/IP", "DNS", "HPC", "Multithreading", "Concurrency",
    # security
    "Cybersecurity", "Information security", "Network security", "Cloud security", "Application security",
    "SIEM", "Splunk", "SOC", "Incident response", "Threat detection", "Threat intelligence", "Vulnerability management",
    "Vulnerability assessment", "Penetration testing", "OWASP", "Wireshark", "Nmap", "Burp Suite", "Metasploit",
    "IDS", "IPS", "Firewall", "EDR", "IAM", "Identity and access management", "Zero trust", "Encryption",
    "Cryptography", "PKI", "NIST", "ISO 27001", "SOC 2", "Compliance", "Risk assessment", "Security controls",
    "Forensics", "Malware analysis", "CompTIA Security+", "Security+", "CISSP",
    # practices
    "Agile", "Scrum", "Unit testing", "Testing", "Code review", "Debugging", "Object-oriented", "Data structures",
    "Algorithms", "System design", "API design",
]

ALIASES = {"golang": "Go", "k8s": "Kubernetes", "postgres": "PostgreSQL", "ci/cd pipelines": "CI/CD",
           "amazon web services": "AWS", "microsoft azure": "Azure", "google cloud platform": "GCP"}


def _pattern(term: str) -> re.Pattern:
    esc = re.escape(term)
    if term == "SOC":
        return re.compile(r"(?<![\w])SOC(?!\s?-?2)(?![\w])")
    if term in ("C", "R", "Go"):
        # single-letter or common words: require tech-like context to avoid false hits
        return re.compile(rf"(?<![\w+#.]){esc}(?![\w+#])(?=\s*(?:,|/|\)|and|or|programming|language|\+\+)?)", re.S)
    return re.compile(rf"(?<![\w]){esc}(?![\w])", re.I)


_PATS = {t: _pattern(t) for t in SKILLS}


def find(text: str) -> set[str]:
    text = text or ""
    low = text.lower()
    out = set()
    for t, p in _PATS.items():
        if t in ("C", "R", "Go"):
            # only count these when written in a list of languages, e.g. "C, C++" or "Go and Python"
            if re.search(rf"(?:^|[\s,(/]){re.escape(t)}(?:\s*[,/)]|\s+(?:and|or)\s+[A-Z])", text):
                out.add(t)
        elif p.search(text):
            out.add(t)
    for a, t in ALIASES.items():
        if re.search(rf"(?<!\w){re.escape(a)}(?!\w)", low):
            out.add(t)
    # collapse near-duplicates
    if "REST APIs" in out:
        out.add("REST")
    return out


def coverage(job_text: str, resume_text: str, facts_text: str) -> dict:
    wanted = find(job_text)
    have = find(resume_text)
    facts = find(facts_text)
    covered = sorted(wanted & have)
    missing = wanted - have
    addable = sorted(missing & facts)
    gaps = sorted(missing - facts)
    pct = round(100 * len(covered) / len(wanted)) if wanted else 100
    return {"job_keywords": sorted(wanted), "covered": covered, "add_from_facts": addable, "gaps": gaps, "coverage_pct": pct}


def report(c: dict) -> str:
    lines = [f"Keyword coverage: {c['coverage_pct']}% of the {len(c['job_keywords'])} skills this job names."]
    if c["covered"]:
        lines.append("On your resume: " + ", ".join(c["covered"]))
    if c["add_from_facts"]:
        lines.append("In your facts but not on this resume: " + ", ".join(c["add_from_facts"]))
    if c["gaps"]:
        lines.append("The job wants these and your facts don't have them (left out on purpose): " + ", ".join(c["gaps"]))
    return "\n".join(lines)
