-- Настраивает владелец, на отдельной пустой учебной базе.
CREATE ROLE b_reader NOLOGIN;
CREATE ROLE broker LOGIN CREATEROLE NOINHERIT PASSWORD :'broker_password';
GRANT b_reader TO broker WITH ADMIN OPTION;
CREATE SCHEMA docs;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE TABLE docs.revisions(rev text PRIMARY KEY, approved boolean NOT NULL, body text NOT NULL);
INSERT INTO docs.revisions VALUES ('B1', true, convert_from(decode(:'b1', 'hex'), 'UTF8')),
                                   ('B2', false, convert_from(decode(:'b2', 'hex'), 'UTF8'));
CREATE TABLE docs.permit (
    actor name, rev text REFERENCES docs.revisions, until_at timestamptz NOT NULL,
    withdrawn boolean NOT NULL DEFAULT false, PRIMARY KEY(actor, rev)
);
CREATE TABLE docs.ended(actor name PRIMARY KEY, by_role name DEFAULT session_user);
GRANT USAGE ON SCHEMA docs TO b_reader, broker;
GRANT INSERT(actor) ON docs.ended TO broker;

-- Одна строка с причиной. В отказе нет текста.
CREATE VIEW docs.source WITH (security_barrier=true) AS
SELECT rev, reason, CASE WHEN reason = 'OK' THEN body END AS body
FROM (
    SELECT r.rev, r.body,
           CASE WHEN r.rev <> 'B1' OR NOT r.approved THEN 'DRAFT'
                WHEN p.actor IS NULL THEN 'NO_GRANT'
                WHEN statement_timestamp() >= p.until_at THEN 'EXPIRED'
                WHEN p.withdrawn THEN 'REVOKED'
                ELSE 'OK' END AS reason
    FROM docs.revisions AS r
    LEFT JOIN docs.permit AS p ON p.rev = r.rev AND p.actor = session_user
) checked;
GRANT SELECT ON docs.source TO b_reader;
