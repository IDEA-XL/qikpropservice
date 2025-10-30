"""
QikProp API Wrapper Library

Provides all the functions which can be called from the CLI or as a library
"""

from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from time import sleep
from typing import Dict, List, Optional, Tuple, Union

import csv
import tarfile

from tqdm import tqdm
import requests

from .data_models import StatusCodes, StatusGETReturn, QikPropOptions, SeverHelloGETResponse
from .hashing import generate_checksum_file, DEFAULT_HASH_FUNCTION


class _UpdateProgressBar:
    def __init__(self, enabled=False, size_in_bytes=0):
        self.enabled = enabled
        self.size_in_bytes = size_in_bytes
        self.progress_bar = None
        if enabled:
            self.progress_bar = tqdm(total=self.size_in_bytes, unit='iB', unit_scale=True)

    def update(self, length):
        if self.enabled:
            self.progress_bar.update(length)

    def close(self):
        if self.enabled:
            self.progress_bar.close()

@contextmanager
def _handle_progress_bar(size, enable=False):
    progress_bar = _UpdateProgressBar(enabled=enable, size_in_bytes=size)
    yield progress_bar
    progress_bar.close()


class QikpropAsAService:
    """
    QikProp As A Service API Endpoint wrapper.

    A class which wraps, calls, and handles the outputs from the
    """

    def __init__(self,
                 server="http://qikprop.molssi.org/api/v1",
                 status_endpoint="/status",
                 task_endpoint="/tasks",
                 hash_function=DEFAULT_HASH_FUNCTION,
                 blocksize=1024
                 ):
        self.server = server
        self.status_endpoint = status_endpoint
        self.task_endpoint = task_endpoint
        self.hash_function = hash_function
        self.blocksize = blocksize

    def _check_class_id(self, task_id: str = None, filepath: Union[Path, str] = None):
        if not (task_id or filepath):
            raise ValueError("Need either task_id or filepath")
        if filepath:
            checksum = generate_checksum_file(filepath, hash_function=self.hash_function)
            if task_id and checksum != task_id:
                raise ValueError(f"Provided Task ID was {task_id}, but provided filepath of {filepath} generated a "
                                 f"task ID of {checksum}. These should be the same if both are provided")
            task_id = checksum
        return task_id

    def server_status(self):
        """
        Check if the server responds

        Raises
        -------
        requests.exceptions.HTTPError
            If the server does not respond, raises the HTTP error.
        """
        r = requests.get(self.server)
        r.raise_for_status()
        response = SeverHelloGETResponse(**r.json())
        return True, response.dict()

    def get_status(self, *, task_id: str = None, filepath: Union[Path, str] = None):
        """
        Check the status of a task on the server

        Parameters
        ----------
        task_id : str
            Task ID to query against the server. Either this or filepath is required
            If task_id does not match the checksum/ID computed from the filepath contents, an error is raised
        filepath : Path or str
            Path to the file compute a checksum to generate a task_id. Either this or task_id is required
            If checksum/ID computed from the filepath contents does not match a provided task_id, an error is raised

        Returns
        -------
        success : bool
            If the request was accepted and processed normally. This should always return True if the server is reached
        code : int
            HTTP return code. See the StatusCodes class for expected codes
        data : dict
            Additional data and parameters with the post. "id" key has the task ID

        Raises
        ------
        ValueError
            If a return code is retrieved where the server returns a code not in StatusCodes, then something unexpected
            on the handoff has happened and this should be reported to the developers. 7

        """
        task_id = self._check_class_id(task_id=task_id, filepath=filepath)
        uri = self.server + self.status_endpoint
        r = requests.get(uri, params={"id": task_id})
        if r.status_code in StatusCodes.values:
            return True, r.status_code, StatusGETReturn(**r.json())
        # Something has gone wrong if we got here
        raise ValueError(f"Unexpected return code of {r.status_code} and message\n\n{r.text}")

    def get_result(self,
                   *,
                   task_id: str = None,
                   filepath: Union[Path, str] = None,
                   output_file: Union[Path, str] = Path("result.tar.gz"),
                   use_progress_bar: bool = False,
                   blocksize: Optional[int] = None
                   ):
        """
        Get a processed file (if ready) from the server

        Parameters
        ----------
        task_id : str
            Task ID to query against the server. Either this or filepath is required
            If task_id does not match the checksum/ID computed from the filepath contents, an error is raised
        filepath : Path or str
            Path to the file compute a checksum to generate a task_id. Either this or task_id is required
            If checksum/ID computed from the filepath contents does not match a provided task_id, an error is raised
        output_file : Path or str, Default: "result.tar.gz"
            Name of the tarfile to save when getting data from the server
            If there is a processing error reported by the server, a .err will be added to the suffix
        use_progress_bar : bool, Default: False
            Display a download progress bar. In most cases the QikProp output is very small O(10 kB) so the progress
            bar will resolve faster than it can provide useful data.
        blocksize : int, Optional
            Size of the download blocks to fetch from the request. Useful for breaking up large expected returns so
            data can be streamed to file rather than held in memory. If not set, uses the value set at class
            instantiation.

        Returns
        -------
        success : bool
            If the request was accepted and processed normally
        code : int
            HTTP return code. See the StatusCodes class for expected codes
        data : dict
            Additional data and parameters with the post. "id" key has the task ID

        Raises
        ------
        ValueError
            When the server responds with a particular code indicating that something unexpected happened on the server,
            but it was something which can be debugged through a catch all the server is coded to handle. If you get
            this, you should report it to the developers.
        """
        blocksize = blocksize if blocksize is not None else self.blocksize
        task_id = self._check_class_id(task_id=task_id, filepath=filepath)
        output_file = Path(output_file)  # Ensure Path object
        uri = self.server + self.task_endpoint
        r = requests.get(uri, params={"id": task_id}, stream=True)
        code = r.status_code
        if code == StatusCodes.ready:
            total_size_in_bytes = int(r.headers.get('content-length', 0))
            with _handle_progress_bar(total_size_in_bytes, enable=use_progress_bar) as progress_bar:
                with output_file.open(mode="wb") as output:
                    for data in r.iter_content(blocksize):
                        progress_bar.update(len(data))
                        output.write(data)
            return True, code, {}
        elif code >= 500:
            raise ValueError(f"Something went wrong on the request, but the server detected something unexpected "
                             f"happened in a way it can provide feedback that can be given to the developers. "
                             f"See below for details.\n\n"
                             f"Code {r.status_code}: {r.json()['message']}")
        return False, code, r.json()

    def get_result_parsed(self,
                          *,
                          task_id: str = None,
                          filepath: Union[Path, str] = None,
                          use_progress_bar: bool = False,
                          blocksize: Optional[int] = None
                          ) -> Tuple[bool, int, Dict[str, Union[str, float, int]]]:
        """Fetch result tarball but parse in‑memory and return QikProp CSV as a dict.

        This avoids writing the tar.gz to disk. On success (HTTP 200), returns a
        tuple (True, code, results_dict). For non-ready states, returns
        (False, code, json_payload) matching the API.
        """
        blocksize = blocksize if blocksize is not None else self.blocksize
        task_id = self._check_class_id(task_id=task_id, filepath=filepath)
        uri = self.server + self.task_endpoint
        r = requests.get(uri, params={"id": task_id}, stream=True)
        code = r.status_code
        if code != StatusCodes.ready:
            # Mirror get_result() behavior for non-ready states
            if code >= 500:
                raise ValueError(
                    f"Something went wrong on the request, but the server detected something unexpected "
                    f"happened in a way it can provide feedback that can be given to the developers. "
                    f"See below for details.\n\n"
                    f"Code {r.status_code}: {r.json()['message']}"
                )
            return False, code, r.json()

        # Stream the body, accumulate into bytes buffer, then parse as tar.gz
        total_size_in_bytes = int(r.headers.get('content-length', 0))
        with _handle_progress_bar(total_size_in_bytes, enable=use_progress_bar) as progress_bar:
            buf = BytesIO()
            for chunk in r.iter_content(blocksize):
                if not chunk:
                    continue
                progress_bar.update(len(chunk))
                buf.write(chunk)
        buf.seek(0)

        # Parse tarball to locate QP.CSV (primary); fall back to QP.out when missing
        with tarfile.open(fileobj=buf, mode="r:gz") as tf:
            member = None
            names = {m.name for m in tf.getmembers()}
            for name in ["QP.CSV", "QP.csv", "qp.csv"]:
                if name in names:
                    member = tf.getmember(name)
                    break
            if member is None:
                # Fallback: try to parse QP.out as coarse text
                text_member = None
                for alt in ["QP.out", "qp.out"]:
                    try:
                        text_member = tf.getmember(alt)
                        break
                    except KeyError:
                        continue
                if text_member is None:
                    # Nothing to parse
                    return True, code, {}
                with tf.extractfile(text_member) as f:
                    text = f.read().decode(errors="replace")
                parsed = _parse_qp_out_text(text)
                return True, code, parsed
            # Parse the CSV member
            with tf.extractfile(member) as f:
                csv_text = f.read().decode(errors="replace")
        parsed = _parse_qp_csv(csv_text)
        return True, code, parsed

    def post_task(self,
                  filepath: Union[Path, str],
                  *,
                  options: Union[dict, QikPropOptions] = QikPropOptions()
                  ):
        """
        Post a file to the server for processing

        Parameters
        ----------
        filepath : Path or str
            Path to the file to upload to the server
        options : QikPropOptions or dict matching spec
            Additional options to pass to QikProp, matches the QikPropOptions spec

        Returns
        -------
        success : bool
            If the request was accepted and processed normally
        code : int
            HTTP return code. See the StatusCodes class for expected codes
        data : dict
            Additional data and parameters with the post. "id" key has the task ID

        Raises
        ------
        ValueError
            When the server responds with a particular code indicating that something unexpected happened on the server,
            but it was something which can be debugged through a catch all the server is coded to handle. If you get
            this, you should report it to the developers.
        """
        filepath = Path(filepath)  # Ensure Path object
        checksum = self._check_class_id(filepath=filepath)
        if isinstance(options, dict):
            options = QikPropOptions(**options)
        uri = self.server + self.task_endpoint
        params = {"id": checksum, **options.dict()}
        with filepath.open("rb") as upload_file:
            r = requests.post(uri, data=upload_file, params=params, stream=True)
        code = r.status_code
        data = r.json()
        if code <= 300:
            return True, code, data
        elif code >= 500:
            raise ValueError(f"Something went wrong on the request, but the server detected something unexpected "
                             f"happened in a way it can provide feedback that can be given to the developers. "
                             f"See below for details.\n\n"
                             f"Code {r.status_code}: {r.json()['message']}")
        return False, code, data


def qikprop_as_a_service(filepaths: Union[str, Path, List[Union[str, Path]]],
                         *,  # kwonly args here – keep inputs stable
                         output_tar_names=None,
                         fast: bool = False,
                         similar: int = 20,
                         server_uri: str = "https://qikprop.molssi.org/api/v1",
                         non_exist_ok: bool = False
                         ):
    """
    Run QikProp as a Service over a series of files and generate their results. This is more meant as a helper function.
    If you want to run QikProp on a per-file basis with much more fine-grained control over the options, you can use
    the QikpropAsAService class and methods.

    Parameters
    ----------
    filepaths: str, Path, List of str/Path
        Filepath(s) to be analyzed by QikProp
    output_tar_names: str, Path, List of str/Path equal in size to filepaths, optional
        Output file names from the qikprop service. If not set, output files will
        "{file name without extension}.qpout.tar.gz"
    fast: bool, Default = False
        QikProp Option, Fast processing mode
    similar: int, Default = 20
        QikProp Option, Number of similar molecules to return
    server_uri: str, Default = "https://qikprop.molssi.org/api/v1"
        API endpoint URI
    non_exist_ok: bool, Default = False
        Check if all input files exist or not, if not, an error will be raised
    """
    input_files = []
    output_files = []  # kept for API parity; unused when parsing in memory
    problem_paths = []
    # Process single input
    if isinstance(filepaths, str) or isinstance(filepaths, Path):
        filepaths = [filepaths]
    # De-glob all inputs
    for single_path in filepaths:
        input_files.extend(Path().glob(str(single_path)))
    # Pre-process outputs
    if output_tar_names is not None and len(output_tar_names) != len(input_files):
        raise ValueError(f"Length of output_tar_names does not equal length of globed input files:\n"
                         f"Input files: {str(input_file for input_file in input_files)}\n"
                         f"Output Files: {str(output_tar_name for output_tar_name in output_tar_names)}")
    # Check files exist and prep output files
    for index, input_file in enumerate(input_files):
        if not input_file.exists() and not non_exist_ok:
            problem_paths.append(input_file)
        if output_tar_names is not None:
            output_files.append(output_tar_names[index])
        else:
            tarball_name = input_file.stem + ".qpout.tar.gz"
            output_files.append(input_file.parent / Path(tarball_name))

    # Initialize QikProp Service
    options = QikPropOptions(fast=fast, similar=similar)
    qps = QikpropAsAService(server=server_uri)
    task_ids = []
    task_file_map = {}
    errors = []
    # Upload all tasks
    for filepath, output_path in zip(input_files, output_files):
        success, code, data = qps.post_task(filepath, options=options)
        if success:
            task_ids.append(data["id"])
            task_file_map[data["id"]] = filepath
        else:
            errors.append((filepath, data))
    task_ids = set(task_ids)
    # Process all tasks
    progress = tqdm(total=len(task_ids))
    maximum_waits = 100
    waits = tqdm(total=maximum_waits, position=1, unit="waits")
    counter = 0
    results: Dict[Path, Dict[str, Union[str, float, int]]] = {}
    while True:
        tasks_to_remove = []
        check_codes = []
        for task_id in list(task_ids):
            _, check_code, task_status = qps.get_status(task_id=task_id)
            check_codes.append(check_code)
            # when ready or error, fetch content (in‑memory), parse, and collect
            if check_code in [StatusCodes.ready, StatusCodes.error]:
                filepath = task_file_map[task_id]
                ok, get_code, data = qps.get_result_parsed(task_id=task_id, use_progress_bar=False)
                progress.update(1)
                # in success case 'data' is parsed dict; in non-ready/error cases it's JSON
                if ok:
                    results[Path(filepath)] = data
                else:
                    errors.append((filepath, data))
                tasks_to_remove.append(task_id)
        for task_id in tasks_to_remove:
            task_ids.remove(task_id)

        counter += 1
        waits.update(1)
        if counter >= maximum_waits or len(task_ids) == 0:
            break
        sleep(5)

    # Return all parsed results mapped to input filepaths and any errors encountered
    return {"results": results, "errors": errors}


# --- Parsing utilities ---
def _parse_qp_csv(csv_text: str) -> Dict[str, Union[str, float, int]]:
    """Parse QP.CSV into a flat dict of property -> value.

    The CSV is expected to contain a header row and a single data row for the
    submitted molecule. Values are cast to float/int when possible.
    """
    reader = csv.reader(csv_text.splitlines())
    rows = list(reader)
    if not rows:
        return {}
    header = rows[0]
    data = rows[1] if len(rows) > 1 else []
    parsed: Dict[str, Union[str, float, int]] = {}
    for key, val in zip(header, data):
        key = key.strip()
        v = _coerce_number(val)
        parsed[key] = v
    return parsed


def _parse_qp_out_text(text: str) -> Dict[str, Union[str, float, int]]:
    """Very coarse parser for QP.out as fallback if CSV is missing."""
    parsed: Dict[str, Union[str, float, int]] = {}
    for line in text.splitlines():
        if not line.strip() or (":" not in line and "=" not in line):
            continue
        sep = ":" if ":" in line else "="
        k, v = line.split(sep, 1)
        parsed[k.strip()] = _coerce_number(v.strip())
    return parsed


def _coerce_number(val: str) -> Union[str, float, int]:
    try:
        if val.strip() == "":
            return ""
        # int first
        iv = int(val)
        return iv
    except Exception:
        try:
            fv = float(val)
            return fv
        except Exception:
            return val


# --- Screening logic ---
def _normalize_key(k: str) -> str:
    # Lowercase alnum only; unify a few common variants
    base = "".join(c for c in k.lower() if c.isalnum())
    return base


# Criteria transcribed from qikprop_ref.png (Table 4). Ranges are inclusive.
QIKPROP_CRITERIA: Dict[str, Tuple[str, Union[float, int], Optional[Union[float, int]]]] = {
    _normalize_key("#stars"): ("range", 0, 5),
    _normalize_key("#amine"): ("range", 0, 1),
    _normalize_key("#amidine"): ("range", 0, 0),
    _normalize_key("#acid"): ("range", 0, 1),
    _normalize_key("#amide"): ("range", 0, 1),
    _normalize_key("#rotor"): ("range", 0, 15),
    _normalize_key("#rtvFG"): ("range", 0, 2),
    _normalize_key("mol_MW"): ("range", 130.0, 725.0),
    _normalize_key("Dipole"): ("range", 1.0, 12.5),
    _normalize_key("SASA"): ("range", 300.0, 1000.0),
    _normalize_key("FOSA"): ("range", 0.0, 750.0),
    _normalize_key("FISA"): ("range", 7.0, 330.0),
    _normalize_key("PISA"): ("range", 0.0, 450.0),
    _normalize_key("WPSA"): ("range", 0.0, 175.0),
    _normalize_key("Volume"): ("range", 500.0, 2000.0),
    _normalize_key("donorHB"): ("range", 0.0, 6.0),
    _normalize_key("accptHB"): ("range", 2.0, 20.0),
    _normalize_key("Dip^2/V"): ("range", 0.0, 0.13),
    _normalize_key("ACxDN^.5/SA"): ("range", 0.0, 0.05),
    _normalize_key("glob"): ("range", 0.75, 0.95),
    _normalize_key("QPpolrz"): ("range", 13.0, 70.0),
    _normalize_key("QPlogPC16"): ("range", 4.0, 18.0),
    _normalize_key("QPlogPoct"): ("range", 8.0, 35.0),
    _normalize_key("QPlogPw"): ("range", 4.0, 45.0),
    _normalize_key("QPlogPo/w"): ("range", -2.0, 6.5),
    _normalize_key("QPlogS"): ("range", -6.5, 0.5),
    _normalize_key("CIQPlogS"): ("range", -6.5, 0.5),
    _normalize_key("QPPCaco"): ("min", 25.0, None),  # <25 poor, >500 great
    _normalize_key("QPlogBB"): ("range", -3.0, 1.2),
    _normalize_key("QPPMDCK"): ("min", 25.0, None),  # <25 poor, >500 great
    _normalize_key("QPlogKp"): ("range", -8.0, -1.0),
    _normalize_key("IP(eV)"): ("range", 7.9, 10.5),
    _normalize_key("EA(eV)"): ("range", -0.9, 1.7),
    _normalize_key("#metab"): ("range", 1, 8),
    _normalize_key("QPlogKhsa"): ("range", -1.5, 1.5),
    _normalize_key("HumanOralAbsorption"): ("range", 1, 3),
    _normalize_key("PercentHumanOralAbsorption"): ("min", 25.0, None),
    _normalize_key("SAFluorine"): ("range", 0.0, 100.0),
    _normalize_key("SAamideO"): ("range", 0.0, 35.0),
    _normalize_key("PSA"): ("range", 7.0, 200.0),
    _normalize_key("#NandO"): ("range", 2, 15),
    _normalize_key("RuleOfFive"): ("max", 4, None),
    _normalize_key("RuleOfThree"): ("max", 3, None),
}

# Key aliases to align QP.CSV column names with the reference table.
QIKPROP_KEY_ALIASES = {
    _normalize_key("MW"): _normalize_key("mol_MW"),
    _normalize_key("#rctvFG"): _normalize_key("#rtvFG"),
    _normalize_key("CIlogS"): _normalize_key("CIQPlogS"),
    _normalize_key("#metabol"): _normalize_key("#metab"),
    _normalize_key("HumanAbs"): _normalize_key("HumanOralAbsorption"),
    _normalize_key("QP%HumanAbs"): _normalize_key("PercentHumanOralAbsorption"),
}


def evaluate_against_qikprop_criteria(values: Dict[str, Union[str, float, int]], *,
                                      mode: str = "quick"):
    """Compare parsed QikProp outputs against Table 4 criteria.

    Returns a tuple: (passed: bool, violations: List[str]). Unknown/missing
    properties are ignored (do not cause failure).

    Parameters
    ----------
    values
        Mapping of property name -> value as parsed from QP.CSV.
    mode
        ``"quick"`` (default) checks only Lipinski Rule of Five violations and
        fails if the reported count is > 0. ``"strict"`` applies the full Table 4
        bounds captured in :data:`QIKPROP_CRITERIA`.
    """
    normalized_quick_key = _normalize_key("RuleOfFive")
    normalized_quick_alias = _normalize_key("RuleOf5")
    violations: List[str] = []
    normalized_map = {}
    for k, v in values.items():
        norm = _normalize_key(k)
        # Preserve the first occurrence of a key after normalization
        normalized_map.setdefault(norm, (k, v))

    for alias, canonical in QIKPROP_KEY_ALIASES.items():
        if alias in normalized_map and canonical not in normalized_map:
            normalized_map[canonical] = normalized_map[alias]

    if mode == "quick":
        for key in (normalized_quick_key, normalized_quick_alias):
            if key in normalized_map:
                orig_key, raw_val = normalized_map[key]
                if isinstance(raw_val, (int, float)) and raw_val > 0:
                    violations.append(f"{orig_key}={raw_val} (>0) violates quick RuleOfFive screen")
                return len(violations) == 0, violations
        violations.append("RuleOfFive value missing for quick mode")
        return len(violations) == 0, violations

    if mode != "strict":
        raise ValueError("mode must be 'quick' or 'strict'")

    for key_norm, rule in QIKPROP_CRITERIA.items():
        rule_type, a, b = rule
        # value lookup by normalized key; if absent, skip
        if key_norm not in normalized_map:
            continue
        orig_key, raw_val = normalized_map[key_norm]
        if isinstance(raw_val, (int, float)):
            val = float(raw_val)
        else:
            # Non-numeric; can't validate
            continue

        if rule_type == "range":
            lo, hi = float(a), float(b)  # type: ignore[arg-type]
            if not (lo <= val <= hi):
                violations.append(f"{orig_key}={val} not in [{lo}, {hi}]")
        elif rule_type == "min":
            lo = float(a)
            if val < lo:
                violations.append(f"{orig_key}={val} < {lo}")
        elif rule_type == "max":
            hi = float(a)
            if val > hi:
                violations.append(f"{orig_key}={val} > {hi}")

    return len(violations) == 0, violations


def qikprop_reasonable(input_molecule: Union[str, Path], *,
                       fast: bool = False,
                       similar: int = 20,
                       server_uri: str = "https://qikprop.molssi.org/api/v1",
                       non_exist_ok: bool = False,
                       mode: str = "quick") -> bool:
    """Run QikProp for a single molecule and return True if all criteria pass.

    input_molecule can be a path to an existing molecular file (e.g. .mol/.sdf).
    If a string is provided and no file exists at that path, the string is
    interpreted as a SMILES and converted to a temporary MOL file when RDKit is
    available. No result tarball is written to disk; parsing happens in memory.
    """
    # Resolve input: file path → Path; SMILES → temporary file (if possible)
    tmp_path: Optional[Path] = None
    if isinstance(input_molecule, Path) or (isinstance(input_molecule, str) and Path(input_molecule).exists()):
        filepath = Path(input_molecule)
    else:
        # Attempt SMILES → MOL with RDKit if present
        try:
            from rdkit import Chem  # type: ignore
        except Exception:
            raise ValueError("SMILES provided but RDKit is not available to convert to MOL. "
                             "Please pass a path to a .mol/.sdf file or install RDKit.")
        mol = Chem.MolFromSmiles(str(input_molecule))
        if mol is None:
            raise ValueError("Could not parse SMILES string")
        molblock = Chem.MolToMolBlock(mol)
        from tempfile import NamedTemporaryFile
        ntf = NamedTemporaryFile(delete=False, suffix=".mol")
        ntf.write(molblock.encode())
        ntf.flush()
        ntf.close()
        tmp_path = Path(ntf.name)
        filepath = tmp_path

    try:
        # Submit and poll
        options = QikPropOptions(fast=fast, similar=similar)
        qps = QikpropAsAService(server=server_uri)
        success, code, data = qps.post_task(filepath, options=options)
        if not success:
            raise RuntimeError(f"POST failed: {data}")

        task_id = data["id"]
        # Simple poll loop (short, same as above)
        maximum_waits = 100
        for _ in range(maximum_waits):
            _, check_code, _ = qps.get_status(task_id=task_id)
            if check_code == StatusCodes.ready:
                ok, _, parsed = qps.get_result_parsed(task_id=task_id)
                if not ok:
                    raise RuntimeError("Result fetch failed")
                passed, _violations = evaluate_against_qikprop_criteria(parsed, mode=mode)
                return passed
            elif check_code == StatusCodes.error:
                # Fetch and drop, but report failure
                ok, _, _ = qps.get_result_parsed(task_id=task_id)
                return False
            sleep(5)
        # Timed out
        raise TimeoutError("QikProp task did not complete in allotted time")
    finally:
        # Cleanup temporary file if created
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass
