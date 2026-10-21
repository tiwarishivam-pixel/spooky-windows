from clicky.core.app_configuration import PROJECT_ROOT_DIRECTORY


def test_project_root_is_the_folder_that_holds_env_example():
    # .env is loaded from PROJECT_ROOT_DIRECTORY, so it must be the repo root,
    # the same folder as .env.example, not the clicky package folder.
    assert (PROJECT_ROOT_DIRECTORY / ".env.example").is_file()
    assert (PROJECT_ROOT_DIRECTORY / "pyproject.toml").is_file()
