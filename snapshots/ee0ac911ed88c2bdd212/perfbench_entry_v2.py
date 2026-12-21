from organizer_v2.engine import Engine, Options
from perfbench_workload import run

if __name__ == '__main__':
    run(engine_factory=lambda database: Engine(database, Options(workers=8)))
