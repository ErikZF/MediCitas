param([switch]$LocalCatalog, [switch]$VerifyOnly, [string]$Python = 'python')

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Push-Location $repo
try {
    $batch = 'test-results/warehouse-control'
    if (Test-Path -LiteralPath $batch) {
        & $Python olap/warehouse/generate.py --output $batch --check
    } else {
        & $Python olap/warehouse/generate.py --output $batch
    }
    if ($LASTEXITCODE -ne 0) { throw 'Fixture generation failed' }
    $jobs = @('load_warehouse.py', 'verify_warehouse.py')
    if ($VerifyOnly) { $jobs = @('verify_warehouse.py') }

    if ($LocalCatalog) {
        # Separate Docker invocations share the same named volume and Derby catalog.
        $volume = 'medicitas_warehouse_smoke'
        foreach ($job in $jobs) {
            docker run --rm --user root --entrypoint /opt/spark/bin/spark-submit `
                -v "${repo}:/workspace:ro" -v "${volume}:/data/medicitas" -w /data/medicitas `
                apache/spark:3.5.10-python3 --master 'local[2]' `
                --conf spark.sql.shuffle.partitions=2 `
                --conf spark.driver.extraJavaOptions=-Dderby.system.home=/data/medicitas/catalog `
                "/workspace/olap/spark/jobs/$job" --batch /workspace/test-results/warehouse-control
            if ($LASTEXITCODE -ne 0) { throw "Spark job failed: $job" }
        }
    } else {
        docker compose --profile olap up -d --build --wait db_olap_meta hive-metastore spark-thrift-server
        if ($LASTEXITCODE -ne 0) { throw 'OLAP infrastructure failed' }
        docker cp olap/. spark_thrift_MediCitas:/tmp/medicitas-olap
        if ($LASTEXITCODE -ne 0) { throw 'Copying jobs failed' }
        docker cp "$batch/." spark_thrift_MediCitas:/tmp/medicitas-control
        if ($LASTEXITCODE -ne 0) { throw 'Copying fixture failed' }
        foreach ($job in $jobs) {
            docker exec spark_thrift_MediCitas /opt/spark/bin/spark-submit --master 'local[2]' `
                --conf spark.sql.shuffle.partitions=2 "/tmp/medicitas-olap/spark/jobs/$job" `
                --batch /tmp/medicitas-control
            if ($LASTEXITCODE -ne 0) { throw "Spark job failed: $job" }
        }
        docker exec spark_thrift_MediCitas /opt/spark/bin/beeline `
            -u jdbc:hive2://localhost:10000 `
            -e 'SELECT COUNT(*) AS appointments FROM wh.fact_appointment;'
        if ($LASTEXITCODE -ne 0) { throw 'Spark Thrift query failed' }
    }
} finally {
    Pop-Location
}
