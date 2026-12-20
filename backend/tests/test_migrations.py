from alembic import command


def test_models_match_the_migrations(alembic_config):
    command.check(alembic_config)


def test_migrations_run_down_and_up_again(alembic_config):
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
