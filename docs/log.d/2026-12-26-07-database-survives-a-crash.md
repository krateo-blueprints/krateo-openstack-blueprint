---
type: Log
title: MariaDB keeps answered commits through a crash of its node
description: innodb_doublewrite and innodb_flush_log_at_trx_commit are 1; measured with 20 power cuts each.
---
- **MariaDB: an answered commit survives a crash of the node.** The chart runs one server but kept OpenStack-Helm's values for three
  (`innodb_flush_log_at_trx_commit=2`, `innodb_doublewrite=0`). In a test 19 of 20 power cuts under load lost answered commits, and a half written
  page kept the server from starting in 4 of 5 cases. With both at 1 nothing was lost in 20 cuts and all 5 pages were repaired. One connection
  writes about half as many commits per second, 32 connections about 5 % fewer. The update restarts MariaDB once.
