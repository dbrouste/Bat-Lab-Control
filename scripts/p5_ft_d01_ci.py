"""Read the job-name projection of the fixed target tests workflow."""
from collections import Counter
from itertools import product
import re

from scripts.p5_ft_d01_scope import Refused


KEY = r"[A-Za-z_][A-Za-z0-9_-]*"
VARIABLE = re.compile(r"\$\{\{\s*matrix\.(" + KEY + r")\s*\}\}")


def scalar(value):
    value = value.strip().strip("'\"")
    if not re.fullmatch(r"[A-Za-z0-9 ,._+()/\[\]\${}:-]+", value):
        raise Refused("unsupported tests workflow job value")
    return value


def job_names(job, lines):
    name, axes, matrix, seen_matrix, axis = None, {}, False, False, None
    for line in lines:
        if line.startswith("    steps:"):
            break
        if line.startswith("    name:"):
            if name is not None:
                raise Refused("duplicate tests workflow job name")
            name = scalar(line.split(":", 1)[1])
        elif line.startswith("      matrix:"):
            if seen_matrix or line != "      matrix:":
                raise Refused("duplicate tests workflow matrix")
            matrix = seen_matrix = True
        elif matrix:
            match = re.fullmatch(r"        (" + KEY + r"):\s*(.*)", line)
            item = re.fullmatch(r"\s{8,}-\s+(.+)", line)
            if match:
                axis, values = match.groups()
                if axis in axes or axis in {"include", "exclude"}:
                    raise Refused("unsupported tests workflow matrix")
                if values and not (values.startswith("[") and values.endswith("]")):
                    raise Refused("unsupported tests workflow matrix list")
                axes[axis] = [scalar(value) for value in values[1:-1].split(",")] if values else []
            elif item and axis:
                axes[axis].append(scalar(item[1]))
            elif line.startswith("        "):
                raise Refused("unsupported tests workflow matrix entry")
            else:
                matrix = False
    if seen_matrix and (not axes or any(not values for values in axes.values())):
        raise Refused("empty tests workflow matrix")
    names = []
    for values in product(*axes.values()):
        if len(names) >= 100:
            raise Refused("tests workflow matrix bound exceeded")
        context = dict(zip(axes, values))
        if name is None:
            rendered = job + (" (" + ", ".join(values) + ")" if values else "")
        else:
            if not set(VARIABLE.findall(name)) <= context.keys():
                raise Refused("unknown tests workflow matrix variable")
            rendered = VARIABLE.sub(lambda match: context[match[1]], name)
        if "${{" in rendered:
            raise Refused("unsupported tests workflow job expression")
        names.append(rendered)
    return names


def expected_jobs(source):
    """Expand the static DSP/UI jobs from the workflow at the exact candidate SHA."""
    lines = [line.split(" #", 1)[0].rstrip() for line in source.decode("utf-8-sig").splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    if lines.count("jobs:") != 1:
        raise Refused("missing tests workflow jobs")
    jobs = {}
    job = None
    for line in lines[lines.index("jobs:") + 1:]:
        if not line.startswith(" "):
            break
        match = re.fullmatch(r"  (" + KEY + r"):", line)
        if match:
            job = match[1]
            if job in jobs:
                raise Refused("duplicate tests workflow job")
            jobs[job] = []
        elif job and line.startswith("    "):
            jobs[job].append(line)
        else:
            raise Refused("unsupported tests workflow jobs")
    rendered = [(job, name) for job, lines in jobs.items() for name in job_names(job, lines)]
    suites = [{name for job, name in rendered
               if re.search(r"\b" + suite + r"\b", (job + " " + name).replace("_", " "), re.I)}
              for suite in ("DSP", "UI")]
    if not all(suites) or len(suites[0] | suites[1]) < 2:
        raise Refused("tests workflow lacks DSP or UI job")
    names = [name for _, name in rendered]
    if len(set(names)) != len(names):
        raise Refused("tests workflow job names are ambiguous")
    return Counter(names)
