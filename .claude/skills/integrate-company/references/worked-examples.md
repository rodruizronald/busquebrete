# Worked examples (three of the corpus entries in `catalog/companies.py`)

| Company | `sample_job_url` | derived prefix | link shape | note |
|---|---|---|---|---|
| Growth Acceleration Partners | `.../jobs/7540236-senior-python-aws-software-engineer` | `/jobs` | id in **path** | board on company's own host |
| Akurey | `.../careers/requirements/271/` | `/careers/requirements` | id in **query** (`?pId=180`) | path-form sample chosen so prefix is right; real links are query-style |
| Golabs Tech | `https://recruitcrm.io/apply/17760976583210110395Pmz` | `/apply` | id in **path** | `job_board_url` is the **ATS host** (`recruitcrm.io`), not golabs.com |

These illustrate the three things that most often need adjusting: path vs.
query shape, picking the sample so the prefix is correct, and pointing
`job_board_url` at the host that actually serves the jobs.
