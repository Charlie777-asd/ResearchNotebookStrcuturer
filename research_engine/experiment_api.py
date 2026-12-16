"""Local PS-9 routes. These routes never use Pulse or external services."""

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from research_engine.intelligence.experiment_records import extract_experiment_records
from research_engine.validation.experiment_records import (
    experiment_evolution, reproducibility_report, validate_experiment_records,
)

experiment_api = Blueprint('experiment_records', __name__, url_prefix='/api/experiment-records')


@experiment_api.before_request
def bound_experiment_request():
    request.max_content_length = 4 * 1024 * 1024


@experiment_api.post('/extract')
def extract():
    body = request.get_json()
    if not isinstance(body, dict):
        raise BadRequest()
    blocks = body.get('blocks')
    assignments = body.get('assignments') or {}
    if (not isinstance(blocks, list) or len(blocks) > 5000 or
            any(not isinstance(block, dict) or not isinstance(block.get('id'), str) or
                not isinstance(block.get('text', ''), str) or
                not isinstance(block.get('metadata', {}), dict) for block in blocks) or
            not isinstance(assignments, dict) or
            any(not isinstance(ids, list) or any(not isinstance(item, str) for item in ids) for ids in assignments.values())):
        return jsonify(error='The experiment source inventory is invalid or exceeds its size limit.'), 400
    if sum(len(block.get('text') or '') for block in blocks) > 600_000:
        return jsonify(error='Review fewer source passages in one project.'), 413
    try:
        return jsonify(extract_experiment_records(blocks, assignments))
    except (TypeError, ValueError, AttributeError, KeyError):
        return jsonify(error='The source data could not be read as experiment records.'), 400


@experiment_api.post('/review')
def review():
    body = request.get_json()
    if not isinstance(body, dict):
        raise BadRequest()
    snapshot, previous = body.get('snapshot'), body.get('previous')
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('experiments'), list):
        return jsonify(error='Open a valid experiment record collection.'), 400
    try:
        reports = validate_experiment_records(snapshot)
        changes = experiment_evolution(snapshot, reports, previous, body.get('pair'))
        return jsonify(runs=reports, comparisons=changes,
                       report=reproducibility_report(snapshot, reports, changes) if body.get('report') is True else None)
    except (TypeError, ValueError, KeyError, AttributeError):
        return jsonify(error='The experiment record collection could not be reviewed.'), 400
