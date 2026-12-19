-- Runs once, when the data volume is first created.
CREATE EXTENSION IF NOT EXISTS vector;

-- Separate database for the integration test suite.
CREATE DATABASE support_assistant_test;
\connect support_assistant_test
CREATE EXTENSION IF NOT EXISTS vector;
