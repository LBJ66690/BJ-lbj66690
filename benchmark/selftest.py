"""Generate a demonstrative report with a scripted model and local application only."""
from argparse import Namespace
import json
import os
from unittest.mock import patch

import httpx2

from .cli import conditions, run_plan
from .core import ROOT, RUNS, assignments, load_matrix, manifest, new_run, write_json
from .materials import Materials
from .test_product import scripted_model, scripted_weather


def main():
    matrix=load_matrix()
    material=Materials(ROOT)
    seed=20261203
    chosen=[r["key"] for r in assignments(matrix,seed)
            if r["id"] in {"GZ-UNDERSTANDING-004","GZ-BUSINESS-ACCEPTANCE-002","GZ-TOOL-DECISION-003"}]
    def provider(request):
        body = json.dumps(json.loads(request.content),ensure_ascii=False)
        if "梵净山东门" in body:
            return scripted_weather(request)
        return scripted_model(request)
    with patch.dict(os.environ,{"MAAS_API_KEY":"offline-test-credential"}):
        plan=manifest(matrix,seed,chosen,40,conditions(material))
        path=new_run(RUNS)/"plan.json"
        write_json(path,plan,new=True)
        result=run_plan(matrix,material,Namespace(plan=path,authorize_live=False,browser=True,resume=None),
                        mock=httpx2.MockTransport(provider))
    # The report deliberately leaves official judgments unresolved.
    return result


if __name__=="__main__":
    raise SystemExit(main())
