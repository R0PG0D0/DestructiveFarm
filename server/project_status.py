from server import app


def get_project_status() -> dict[str, object]:
    """Return the project name and registered workspace routes."""
    return {
        'project': 'RoundBreaker',
        'workspaces': {
            'home': 'index' in app.view_functions,
            'awd': 'awd_workspace' in app.view_functions,
            'hunting': 'bug_race_workspace' in app.view_functions,
            'hunting_look': 'hunting_look_result' in app.view_functions,
            'hunting_repositories': 'hunting_repository_workspace' in app.view_functions,
        },
    }
