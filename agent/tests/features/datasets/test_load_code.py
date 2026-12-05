"""The load code the agent gives for downloaded and created data files."""

from sillytherin_agent.features.datasets.rules import load_code

IRIS = "/work/datasets/hf-scikit-learn--iris"


def download(*files: str, path: str = IRIS) -> dict:
    """A dataset_list row for a download: `files` are /work paths, as DatasetRecordView has them."""
    return {
        "origin": "downloaded",
        "path": path,
        "files": [f"{path}/{f}" for f in files],
    }


def created(path: str) -> dict:
    return {"origin": "created", "path": path, "files": [path]}


# ---- Load code is the same as the tab's · unit
# Baseline: Given a ready download with `iris.csv` · When `load_code(view)`


def test_download_csv_load_code_matches_the_panel():
    # Positive · Changed: —
    # Then: `import pandas as pd\n\ndf = pd.read_csv("/work/datasets/hf-scikit-learn--iris/iris.csv")\ndf.head()\n`
    # Demonstrates: same code as the tab
    assert load_code(download("iris.csv")) == (
        'import pandas as pd\n\ndf = pd.read_csv("/work/datasets/hf-scikit-learn--iris/iris.csv")\ndf.head()\n'
    )


def test_created_file_load_code_reads_its_work_path():
    # Positive · Changed: created `/work/data.csv`
    # Then: `pd.read_csv("/work/data.csv")`
    assert (
        load_code(created("/work/data.csv"))
        == 'import pandas as pd\n\ndf = pd.read_csv("/work/data.csv")\ndf.head()\n'
    )


def test_more_than_five_tables_adds_a_comment():
    # Positive · Changed: 7 CSVs
    # Then: 5 `df` lines + `# 2 more data files in …/`
    code = load_code(download(*[f"t{i}.csv" for i in range(7)]))
    lines = code.splitlines()
    assert [line.split(" = ")[0] for line in lines if " = pd." in line] == [
        "df",
        "df2",
        "df3",
        "df4",
        "df5",
    ]
    assert f"# 2 more data files in {IRIS}/" in lines
    assert lines[-1] == "df.head()"


def test_download_without_data_files_lists_the_folder():
    # Negative · Changed: only `.txt`
    # Then: `os.listdir` code
    assert (
        load_code(download("README.txt"))
        == f'import os\n\nfolder = "{IRIS}"\nprint(sorted(os.listdir(folder)))\n'
    )


def test_created_non_table_file_prints_its_start():
    # Negative · Changed: unknown extension
    # Then: `print(open("/work/x").read(2000))`
    assert load_code(created("/work/x")) == 'print(open("/work/x").read(2000))\n'
