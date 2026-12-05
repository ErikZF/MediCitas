\getenv olap_reader_password OLAP_READER_PASSWORD
\if :{?olap_reader_password}
\else
\set olap_reader_password ''
\endif
SELECT :'olap_reader_password' <> '' AS olap_reader_has_password \gset
\if :olap_reader_has_password
ALTER ROLE olap_reader PASSWORD :'olap_reader_password';
\else
\echo 'OLAP_READER_PASSWORD is empty: olap_reader password left unchanged'
\endif
