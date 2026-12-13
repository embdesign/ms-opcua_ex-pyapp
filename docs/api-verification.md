# Verified asyncua API (as used by this project)

The product contract requires verifying the real library API instead of inventing
methods. Everything below was read from the installed package (`asyncua 2.1.0`)
via `inspect`/source inspection and is exercised by the test suite. Sections are
added **as the features that need them land** — a capability with no section here
has no verified API and must not be implemented from memory.

Environment: Python 3.12 · asyncua 2.1.0 · PySide6 6.11.3 · cryptography 50.0.2 · uv.

## Client

| API | Verified behaviour |
|---|---|
| `Client(url, timeout=4, watchdog_intervall=1.0, auto_reconnect=False, …)` | `timeout` is the per-request timeout in seconds |
| Instance attributes | `application_uri`, `name`, `session_timeout` (ms), `secure_channel_timeout` (ms), `max_messagesize`, `max_chunkcount`, `security_policy`, `user_certificate`, `user_private_key` |
| `client.session` | **does not exist**; the session is `client.uaclient.session` (`UaSession`) |
| `client.state` | `UaClientState` (`disconnected`, `connecting`, `socket_open`, `channel_open`, `connected`, `reconnecting`, `disconnecting`) |
| `await client.connect(...)` / `await client.disconnect()` | `disconnect()` closes session, channel and socket; `disconnect_socket()` itself is synchronous |
| `await client.set_security(policy_class, certificate, private_key, private_key_password=None, server_certificate=None, mode=SignAndEncrypt, certificate_chain=None)` | **coroutine**. With `server_certificate=None` it opens a discovery channel and installs the server certificate it finds — this project always passes approved DER bytes to avoid that implicit trust |
| `load_client_certificate(path)` / `load_private_key(path, password=None)` | routines; set the *user* certificate for `ActivateSession` |
| `get_endpoints()` | channel-level service, no session required |
| `connect_and_get_server_endpoints()` | `_with_temp_channel(self.get_endpoints)` — socket + Hello + OpenSecureChannel, then close |
| `find_servers()` | channel-level `FindServers` request; used by the directory lookup without a session |
| `find_endpoint(endpoints, security_mode, policy_uri)` | **staticmethod** |
| `get_namespace_array()`, `get_node()`, `get_root_node()`, `get_objects_node()` | as expected |

## Node

| API | Verified behaviour |
|---|---|
| `get_children(refs=33, nodeclassmask=0)` | one Browse per node |
| `get_references(refs=31, direction=2, …)` | returns `ReferenceDescription` list |
| `get_children_descriptions(...)` | has **no** continuation-point parameter; follows `BrowseNext` internally with `ReleaseContinuationPoints=False` (never releases) — this project therefore uses the session-level browse below |
| `read_attributes(attrs)` | returns `list[DataValue]`, does **not** raise on bad StatusCodes |
| `get_access_level()` | `ua.AccessLevel.parse_bitfield(int)`; `AccessLevel` enum values are **bit positions** (`CurrentRead = 0`, `CurrentWrite = 1`, …), not masks |
| `read_data_value(raise_on_bad_status=True)` / `read_value()` | as expected |

## Session (used directly for continuation points)

```python
UaSession.browse(ua.BrowseParameters)      -> list[ua.BrowseResult]
UaSession.browse_next(ua.BrowseNextParameters) -> list[ua.BrowseResult]
UaSession.read(ua.ReadParameters)          -> list[ua.DataValue]
```

* `ua.BrowseParameters: View, RequestedMaxReferencesPerNode, NodesToBrowse` — set
  `params.View.Timestamp = ua.get_win_epoch()` as asyncua does.
* `ua.BrowseResult: StatusCode, ContinuationPoint, References`.
* `ua.BrowseNextParameters: ReleaseContinuationPoints, ContinuationPoints`.
* `ua.ReadValueId: NodeId, AttributeId, IndexRange, DataEncoding`.
* `session.read` does **not** raise on a bad StatusCode; the caller inspects each
  `DataValue.StatusCode` (see `opcua/attributes.py`, `opcua/value_read.py`).

## Types and encodings

* `ua.StatusCode` is a small dataclass wrapper: `int(code)` fails, use `code.value`;
  `code.name` and `code.is_good()` work.
* `ua.ExpandedNodeId` **subclasses** `ua.NodeId` — test it first when dispatching.
* `ua.DataValue: Encoding, Value, StatusCode, SourceTimestamp, ServerTimestamp,
  SourcePicoseconds, ServerPicoseconds`; `DataValue.Value` is a `ua.Variant`
  (`.Value`, `.VariantType`, `.Dimensions`, `.is_array`).
* `ua.ExtensionObject(TypeId, Body)` is **frozen** and its constructor accepts only
  `TypeId` and `Body`; `Encoding` stays `0` even for a binary body.
* `ua.LocalizedText: Encoding, Locale, Text`; the constructor is **text-first**:
  `ua.LocalizedText("text", "en")`. `ua.QualifiedName: NamespaceIndex, Name`
  (positional order `QualifiedName(name, namespace_index)` works).
* Attribute ids: NodeId 1, NodeClass 2, BrowseName 3, DisplayName 4, Description 5,
  Value 13, DataType 14, ValueRank 15, ArrayDimensions 16, AccessLevel 17,
  UserAccessLevel 18.
* Bit fields are modelled two different ways and must not be decoded with the same
  helper: `ua.AccessLevel` and `ua.EventNotifier` carry bit **positions**
  (`EventNotifier.SubscribeToEvents == 0`) and decode with `Enum.parse_bitfield(value)`;
  `ua.AttributeWriteMask`, `ua.AccessRestrictionType` and `ua.PermissionType` carry
  bit **masks** (`AttributeWriteMask.AccessLevel == 1`,
  `AttributeWriteMask.EventNotifier == 128`) and decode by testing `value & int(member)`.
* ObjectIds used: References 31, HierarchicalReferences 33, HasChild 34, Organizes 35,
  HasTypeDefinition 40, HasSubtype 45, HasProperty 46, HasComponent 47.
* **OPC UA `ValueRank` is not "0 = scalar"**: `-1` is a scalar, `0` means "one or more
  dimensions" and is what asyncua-based servers report for array variables. The single
  place that decides this is `defaults`/value parsing, never a per-caller comparison.

## Security

* Policy classes live in `asyncua.crypto.security_policies`: `SecurityPolicyNone`,
  `Basic128Rsa15`, `Basic256`, `Basic256Sha256`, `Aes128Sha256RsaOaep`,
  `Aes256Sha256RsaPss`; each exposes `.URI` (no `.Mode`).
* URIs: `http://opcfoundation.org/UA/SecurityPolicy#None | #Basic128Rsa15 | #Basic256 |
  #Basic256Sha256 | #Aes128_Sha256_RsaOaep | #Aes256_Sha256_RsaPss`.
* `ua.MessageSecurityMode`: `Invalid=0, None_=1, Sign=2, SignAndEncrypt=3` (the member
  is `None_`).
* `ua.UserTokenType`: `Anonymous=0, UserName=1, Certificate=2, IssuedToken=3`.
* `ua.EndpointDescription: EndpointUrl, Server, ServerCertificate, SecurityMode,
  SecurityPolicyUri, UserIdentityTokens, TransportProfileUri, SecurityLevel`.
* `Client.set_security` calls `uacrypto.check_certificate(cert, application_uri,
  socket.gethostname())` on the *client* certificate: the certificate must contain the
  application URI, otherwise the call fails.
* **No Part 6 ECC.** `asyncua.crypto.security_policies` in 2.1.0 exports only the six
  policies above. There is no `SecurityPolicyEcc*`, and `ua.SecurityPolicyType` has no
  ECC member. ECC endpoints therefore cannot be used at all; the client only names such
  policies in its diagnostics.

## Server (demo/tests only)

* `await Server.init()`; `server.set_endpoint(url)`, `set_server_name` are synchronous;
  `await server.set_application_uri(uri)` is a **coroutine**; `await server.set_build_info(...)`.
* `await server.start()` / `await server.stop()`.
* `Server(user_manager=...)` → `InternalServer(user_manager=...)`; a
  `UserManager.get_user(...)` returning `None` makes the server answer `ActivateSession`
  with `BadUserAccessDenied`.
* The `certificate` argument of `get_user` is the secure-channel peer certificate; for
  `SecurityPolicy#None` it is an empty `bytes` value, so it must be tested for
  truthiness, not `is not None`.
* `Node.add_object(nodeid, browsename)` / `Node.add_variable(nodeid, browsename, val)`
  / `Node.add_method(nodeid, browsename, callback, [input variant types],
  [output variant types])`.
* `create_custom_data_type(idx, name, basetype, properties=None, description=None)` is a
  coroutine; its `properties=` shortcut reuses the DataType's own NodeId for every member
  node and fails with `BadNodeIdExists` when `idx` is a `NodeId` — this project adds
  properties explicitly.
* `Server.historize_node_data_change(node, period, count, ...)` and
  `Server.historize_node_event(node, period, count)` register nodes with the in-memory
  `HistoryManager`; the event generator must exist **before** `historize_node_event`
  (it resolves the event type through the `GeneratesEvent` reference). The demo server
  historizes Temperature/Speed and the Server object's events behind `--history`.
* `await server.get_event_generator(etype, emitting_node)` returns an `EventGenerator`;
  `await generator.trigger(message="…")` publishes one event and sets the source's
  `EventNotifier`. The asyncua server (2.1.0) supports event monitored items **only on
  the Server object** — any other source is answered `BadServiceUnsupported`.
* `InternalServer.bind_condition_methods` defaults to `False` (the standard condition
  method nodes exist without callbacks); the demo server sets it to `True` before
  `Server.init()` so `ConditionRefresh` is callable.
* `XmlExporter(server_or_client, export_values=False)` with `build_etree(node_list,
  add_all_namespaces=False)`, `build_etree_chunked(...)`, `write_xml(path, pretty=True)`
  — no `export_xml_node` helper.

## Subscription (live monitor and the functional test suite)

* `await client.create_subscription(period, handler, publishing=True, queue_maxsize=1000,
  overflow=OverflowPolicy.DROP_OLDEST)` returns a `Subscription`; internally it creates
  the subscription, applies the server's revised parameters and registers it on the client.
* `Subscription.parameters` holds the **effective** parameters after the server's
  revision; a later `update(requested)` copies the **requested** values into it (the
  revised value is in the returned `ModifySubscriptionResult`).
* `Subscription.subscribe_data_change(nodes, attr=AttributeIds.Value, queuesize=0,
  monitoring=MonitoringMode.Reporting, sampling_interval=50.0)` returns **an int for a
  single node**, or a list of `int | StatusCode` for several — handle both shapes.
* Handlers: `DataChangeNotificationHandler` (sync) and `DataChangeNotificationHandlerAsync`
  (coroutine). Both receive `(node, val, data)`; the StatusCode is at
  `data.monitored_item.Value.StatusCode`.
* **A newly created monitored item reports its current value immediately.** A constant
  variable produces exactly one notification; "no further change" is not a broken
  subscription (the functional suite asserts this against the demo server).
* `await subscription.unsubscribe(handle | [handles])` and `await subscription.delete()`;
  `delete()` tolerates a transport that is already gone.
* `subscribe_data_change()` has **no filter parameter**; a `DataChangeFilter` requires
  the low-level path: `ua.MonitoredItemCreateRequest` (`ItemToMonitor` = `ReadValueId`,
  `MonitoringMode`, `RequestedParameters` = `ua.MonitoringParameters` with a unique
  `ClientHandle`) through `await subscription.create_monitored_items([...])`.
* `ua.DataChangeFilter: Trigger, DeadbandType, DeadbandValue`; `DeadbandType.None_ = 0`,
  `Absolute = 1`, `Percent = 2` (percent needs an `EURange` property).
* Runtime changes: `set_monitoring_mode(...)` applies to **all** items and returns a
  StatusCode list; `modify_monitored_item(handle, new_samp_time, new_queuesize,
  mod_filter_val=-1)` keeps the filter at `-1`; `set_publishing_mode(bool)` only pauses
  publishing.

## Event subscriptions (`opcua/event_service.py`)

* `await subscription.subscribe_events(sourcenode=ObjectIds.Server,
  evtypes=ObjectIds.BaseEventType, evfilter=None, queuesize=0,
  where_clause_generation=True)` returns **one int handle** per call; it subscribes the
  source's `AttributeIds.EventNotifier`.
* With `evfilter=None` asyncua builds the filter from the server's event type; `WhereClause`
  generation is skipped for `BaseEventType`. The project always builds its own filter
  (`build_event_filter`) so live and stored reads select the same fields.
* The handler implements `event_notification(event: Event)` (coroutine); `asyncua.common.
  events.Event` exposes each selected field as an attribute named after the clause.
  `EventId` is bytes, `Message` a `LocalizedText`; fields are raw values, not `Variant`s.
* Subscribing one source at a time is deliberate: the single-node path raises
  `UaStatusCodeError` on a bad StatusCode, so per-source isolation needs one call per source.
* Condition fields: subscribing `ConditionType` (`i=2782`) or a subtype selects
  `AckedState`, `ConfirmedState`, `EnabledState`, `Retain`, `ConditionName`, `BranchId`
  plus a `NodeId` field carrying the condition node.

## ConditionRefresh (`write_service.refresh_conditions`)

* `ConditionRefresh` is the standard method `i=3875` (`ua.ObjectIds.
  ConditionType_ConditionRefresh`), a component of the `ConditionType` object `i=2782`,
  with one `UInt32` input (`SubscriptionId`) and no output. Only `ConditionRefresh` is
  called; there is no `ConditionRefresh2` path.
* The call is an ordinary `CallMethodRequest` on the ConditionType object; a refusal
  arrives as `UaStatusCodeError` (`BadSubscriptionIdInvalid` for an unknown id).
* asyncua's server dispatches a method call by `MethodId` only, so the parent object
  merely has to exist; `bind_condition_methods` must be `True` (the demo server sets it).
* The server's evidence is a `RefreshStartEventType` (`i=2787`) / `RefreshEndEventType`
  (`i=2788`) pair plus one notification per retained condition; a where clause can hide
  them, so their absence is **reported, never treated as a failure of the call**.
* It stores nothing, so it needs no confirmation dialog — but the project still records a
  `WriteAuthority` (`operator-dialog`) and sends it through `write_service`.

## Condition state objects (`opcua/condition_state.py`)

* The A&C state variables are **components** of the condition object (`AckedState`,
  `ConfirmedState`, `EnabledState`, `Retain`), found by browsing `HierarchicalReferences`
  (forward, subtypes) — a `HasProperty`-only browse does not find them. There are **no
  `ua.ObjectIds` constants** for them; they are resolved by BrowseName in namespace 0.
* A TwoState variable's machine-readable state is its own Boolean `Id` property
  (`HasProperty`); `Value` is a LocalizedText. `Retain` is a plain Boolean. A state the
  condition does not expose is reported as *not exposed*, never as `False`.
* The asyncua demo server has no condition object; the integration test creates one with
  `add_object` + `add_variable` + `add_property`.

## Stored events (`event_service.read_event_history`)

* `Session.history_read` with `ua.ReadEventDetails` (`StartTime`, `EndTime`,
  `NumValuesPerNode`, `Filter`) returns `HistoryData` of type `ua.HistoryEvent` whose
  `Events` is a list of `ua.HistoryEventFieldList` holding raw `ua.Variant`s in
  `SelectClauses` order.
* `asyncua.common.events.Event.from_event_fields(select_clauses, fields)` rebuilds an
  `Event` with `data_types`, so the live and stored paths share one notification builder.
  `ReadEventDetails` always needs a `Filter` (unlike live subscriptions).
* The server answers stored-event reads only for historized sources
  (`historize_node_event`); the in-memory store returns **newest-first** and never a
  continuation point.

## HistoryUpdate (`history_service`)

Implemented and unit-tested (`tests/unit/test_history_update.py`); reachable through
`client_service.history_update_preview` / `write_history` (the guarded surface).

* `Session.history_update(params)` takes `ua.HistoryUpdateParameters` and returns one
  `ua.HistoryUpdateResult` per detail. There is no `Client.history_update` beyond the
  session delegation.
* `ua.PerformUpdateType` is **Insert=1, Replace=2, Update=3, Remove=4** — there is no
  Delete member; deleting a raw range is `ua.DeleteRawModifiedDetails`
  (`IsDeleteModified=False`).
* asyncua's server has two refusal shapes: `BadNotWritable` per detail for an
  administrator, and a ServiceFault `BadUserAccessDenied` (raised `UaStatusCodeError`)
  for a `User` role. Both are reported, never raised.

## Server status and diagnostics (`opcua/server_diagnostics.py`)

* Standard namespace-0 variables: State 2259, CurrentTime 2258, StartTime 2257,
  SecondsTillShutdown 2992, ShutdownReason 2993, ServerDiagnostics/EnabledFlag 2294,
  ServerDiagnosticsSummary 2275 with counters 2276–2288/3705, capability limits
  MaxNodesPerRead 11705, MaxNodesPerBrowse 11710, MaxMonitoredItemsPerCall 11714,
  MaxBrowseContinuationPoints 2735, MaxSessions 24095, MaxSubscriptions 24096,
  MinSupportedSampleRate 2272.
* `State` is a `ServerState` enum decoded to a number (`0` = Running); uptime is computed
  client-side from CurrentTime − StartTime.
* **asyncua 2.1.0's demo server returns Good StatusCodes with null values** for many of
  these. Good-null means "not provided", never zero; only Bad StatusCodes are errors.

## Raw history (`opcua/history_service.py`)

* `Session.history_read(ua.HistoryReadParameters)` returns one `ua.HistoryReadResult` per
  `NodesToRead` entry. There is **no `Client.history_read`** in 2.1.0 — the call goes
  through the session.
* `ua.ReadRawModifiedDetails`: `IsReadModified`, `StartTime`, `EndTime`,
  `NumValuesPerNode`, `ReturnBounds`. An open range is `ua.get_win_epoch()` on both ends.
* Results carry `StatusCode`, `ContinuationPoint` (bytes, empty when done) and
  `HistoryData.DataValues`. The asyncua server returns **newest-first**; the client sorts
  ascending. Continuation points are released via `ReleaseContinuationPoints`.
* asyncua 2.1.0 has **no** client helper for processed/aggregate/at-time history
  (`read_processed_history`, `read_at_time`, `read_events` do not exist).
* A non-historized node yields a **Good StatusCode with zero values**; the client reports
  it together with the `Historizing` attribute (20) instead of raising.

## Server directory / FindServers (`session_setup.discover_servers`)

* `Client.find_servers(uris=None)` builds `ua.FindServersParameters` and answers on a
  plain `SecurityPolicyNone` channel: no session, no identity, no certificate approval.
* `ua.ApplicationDescription` fields: `ApplicationUri`, `ProductUri`, `ApplicationName`
  (LocalizedText, **text-first** constructor), `ApplicationType`, `DiscoveryUrls`.
* `ServerUris` is a **prefix match on the application URI split by `:`** in asyncua's
  server, so `urn:opcua-workbench` matches `urn:opcua-workbench:demo:server`.
* The demo server implements FindServers and returns itself
  (`urn:opcua-workbench:demo:server`, type `ClientAndServer`).
* `Client.find_servers_on_network()` exists but the asyncua server answers
  `BadUserAccessDenied`; no multicast/LDS path is offered.

## Connection recovery (`session_setup`, opt-in check)

* With `auto_reconnect=False` a closed channel makes the next request fail
  (`ConnectionError`) and `client.state` becomes `disconnected`.
* With `auto_reconnect=True` (passed with `reconnect_max_delay=30`), `connect()` starts a
  supervisor task: on transport loss the state becomes `reconnecting`, the supervisor
  re-opens socket, channel and session with exponential backoff and re-creates live
  subscriptions. Requests during a retry wait at most `reconnect_request_timeout`.
* `client.uaclient.session` is reused across that reconnect, which is why the code always
  reaches the session through the client, never a cached object. The functional suite's
  recovery check **observes** the state instead of calling `connect()` again.

## Browse filters (`models.BrowseOptions`, `opcua/browse.py`)

* `ua.BrowseDescription` = `NodeId`, `BrowseDirection`, `ReferenceTypeId`,
  `IncludeSubtypes`, `NodeClassMask`, `ResultMask`; `ua.BrowseDirection` members are
  `Forward`, `Inverse`, `Both`; `ua.NodeClassMask` is a bit mask from `ua.NodeClass`.
* asyncua's demo server **does** honour `ReferenceTypeId`, `IncludeSubtypes`,
  `NodeClassMask` and `BrowseDirection` (unlike `IndexRange`/`TimestampsToReturn`, which
  it ignores).
* `ua.NodeId.from_string()` raises `ua.UaStringParsingError` for a malformed string; the
  project maps it to `InvalidNodeIdError` so a typo never reaches the socket layer.

## Value read options (`opcua/value_read.py`)

* `ua.ReadParameters`: `MaxAge`, `TimestampsToReturn`, `NodesToRead`; `ua.ReadValueId`:
  `NodeId`, `AttributeId`, `IndexRange`, `DataEncoding`. asyncua's plain read leaves
  `MaxAge = 0` and `TimestampsToReturn = Source`.
* `ua.TimestampsToReturn` members: `Source`, `Server`, `Both`, `Neither`, `Invalid`.
* **asyncua's demo server accepts `IndexRange` and `TimestampsToReturn` and ignores
  them**: asking for `1:3` on `ns=2;s=Samples` returns the full array. The client
  therefore reports the requested options and lets the server be authoritative.
* `MaxAge` is `uint32`; a `QSpinBox` is int32, so the GUI caps at 2 147 483 647 while the
  model accepts the full protocol range.

## Engineering units and value range (`opcua/engineering.py`)

* `EngineeringUnits` (`EUInformation`, `ua.ObjectIds.EUInformation = 887`) and `EURange`
  (`Range`, `ua.ObjectIds.Range = 884`) are **properties** with a namespace-0 BrowseName.
  An **instance** property has a server-assigned NodeId, so it must be found by browsing
  `HasProperty` and matching the BrowseName — reading a well-known NodeId would read the
  type declaration, not the node.
* `session.read(...)` decodes the `ExtensionObject` into `ua.EUInformation` / `ua.Range`
  when the TypeId is a known standard DataType; a Good status with an unexpected type is
  reported as a decode problem, never guessed at.
* The demo server creates the properties with
  `Node.add_property(..., varianttype=ua.VariantType.ExtensionObject, datatype=...)`.

## NodeSet2 export (`opcua/nodeset2.py`)

* `XmlExporter(client, export_values=False)`; `build_etree(node_list,
  add_all_namespaces=False)`; `write_xml(path, pretty=True)`.
* **Value export is a single global switch** (`add_etree_variable` passes
  `self._export_values` down). To write method arguments without enabling value export
  everywhere, a second exporter with `export_values=True` shares the main exporter's
  `_addr_idx_to_xml_idx` mapping and its `<Value>` element is transplanted by NodeId.
* `_add_namespaces` builds the file's namespace table from the **session** namespace array
  of the written nodes — never assume the session index equals the file index.
* A `<UADataType>` without a `DataTypeDefinition` breaks asyncua's importer, so such
  DataTypes are excluded from the file.
* `Server.import_xml(xmlstring=...)` is the independent verifier used by the tests: it
  fails on a missing `ParentNodeId` and warns about dangling references.

## NodeSet2 import (`exporters/nodeset2_loader.py`)

* The `UANodeSet` schema gives defaults: `ValueRank` = **-1**, `AccessLevel` /
  `UserAccessLevel` = **1** (`CurrentRead`). An absent attribute means that value, not
  "unknown" — but an absent `ArrayDimensions` is *not* a schema default and stays `None`
  ("not stated"), because a non-array Variable has none.
* asyncua's `XmlExporter` omits exactly those defaults, so an asyncua-written file cannot
  express an access level of 0; the live side remains the authority on `0`.
* Values are `uax:` elements in `http://opcfoundation.org/UA/2008/02/Types.xsd`; the
  `<Aliases>` block means `DataType="Double"` and `ReferenceType="HasProperty"` must be
  resolved before they are NodeIds.
* The loader refuses any document containing `<!DOCTYPE` or `<!ENTITY` rather than
  relying on parser defaults (`xml.etree` expands internal entities).

## Server-driven write typing (`opcua/type_support.py`)

Used by the `write_service` / `history_service` / `node_management` / `sequence_runner`
send paths; unit-tested in `tests/unit/test_type_support.py`.

* `ua.AttributeIds.DataTypeDefinition` (value `23`) reads a **decoded**
  `ua.EnumDefinition` or `ua.StructureDefinition`. `ua.EnumDefinition.Fields` is a list of
  `ua.EnumField` (**not** `ua.EnumValueType`).
* `ua.StructureField` = `Name`, `Description`, `DataType`, `ValueRank`, `ArrayDimensions`,
  `MaxStringLength`, `IsOptional` (**default `True`**).
* Encoding a structure for a write is `ua.ExtensionObject(TypeId=<DefaultEncodingId>,
  Body=struct_to_binary(...))` inside `ua.Variant(value, VariantType.ExtensionObject)`.
  `ua.datatype_to_varianttype` raises for a custom DataType, so enumerations are sent as
  explicit `Int32` and structures as `ExtensionObject`.
* `Node.read_data_type()` may return a `TwoByte` NodeId for built-ins: compare
  `NamespaceIndex == 0` and `isinstance(identifier, int)`, never the NodeIdType.

## Browse-path resolution (`opcua/path_support.py`)

* asyncua's `Client` has **no** `translate_browsepaths_to_nodeids`; the service lives on
  `client.uaclient` (and its session). `ua.BrowsePath(StartingNode, RelativePath)`
  expects **`ua.RelativePath(Elements=[...])`**, not a plain list.
* `ua.RelativePathElement(ReferenceTypeId, IsInverse, IncludeSubtypes, TargetName)`;
  `TargetName` is a `ua.QualifiedName`. A complete match reports
  `RemainingPathIndex = 0xFFFFFFFF`; a partial target is refused.
* `TargetId` is an `ua.ExpandedNodeId`; a URI-bearing target must be refused or mapped
  explicitly, never stringified blindly.
* The demo server implements the service; the virtual-node web makes
  `tests/integration/test_path_resolution.py` a real end-to-end test.

## Certificate chains and CRLs (`opcua/certificate_chain.py`, `cli.py`)

* `cryptography` 50.0.2 provides `x509.Certificate.verify_directly_issued_by(issuer)`
  (signature **and** CA-ness), `fingerprint(hashes.SHA256())`,
  `load_pem_x509_crl` / `load_der_x509_crl`, `is_signature_valid`,
  `get_revoked_certificate_by_serial_number`, `last_update_utc` / `next_update_utc`.
* A built CRL **must** have a `next_update` (`sign()` raises otherwise), so
  `next_update_utc` is always a datetime for a valid CRL.
* `cryptography.x509.verification` requires a DNS/IP subject, which an OPC UA application
  certificate does not reliably carry — the project builds chains with
  `verify_directly_issued_by` over operator-stored certificates instead. No OCSP request
  is ever made.
* Only trust-store **entries** (approved fingerprints) authorise a connection; an anchor
  or CRL never makes a certificate acceptable.

## Recording storage (stdlib `sqlite3`, `recording/`)

Verified against the installed CPython 3.12 `sqlite3` module and the
`tests/integration/test_recording_durability.py` / `test_recording_replay_isolation.py`
suites:

* `sqlite3.connect("file:<path>?mode=ro", uri=True)` plus `PRAGMA query_only=ON`
  is the only reader path; a WAL database is readable while its writer runs.
* **A connection belongs to the thread that opened it** (`check_same_thread`
  is left on): every reader (catalog query, status, replay construction) opens
  its own short-lived connection inside the executor closure it runs in.
* `journal_mode=WAL` + `synchronous=NORMAL` survives a **process kill**
  (SIGKILL): committed batches read back intact — verified by the durability
  suite. No power-loss guarantee is claimed anywhere.
* `executemany` into a rowid table fills **contiguous rowids**, so one
  `SELECT last_insert_rowid()` after the batch gives `last_id` and
  `last_id - n + 1` gives `first_id` — O(1) batch-witness bounds, no scan.
* The default `wal_autocheckpoint=1000` folds the WAL inside a commit every
  ~1000 pages and was measured stalling single commits **30–47 ms** on the
  development host; `wal_autocheckpoint=10000` removes the stall from the
  measured batches. This changes throughput only, never durability: committed
  rows live in the WAL either way and `close()` runs
  `wal_checkpoint(TRUNCATE)`.
* Measured on the development host: raw SQLite with the recording schema does
  ~1.6M rows/s (batch 2000); the full Python writer path sustains ~15.6–18.7k
  rows/s (19.5–23.4 % of the 80k/s target) on an idle host and ~7.6–9.2k
  (9.5–11.5 %) under host load, across four GIL-bound writer threads (the gap
  is Python and the GIL, not the database; the rate is GIL/CPU-bound and scales
  with load).
  `tests/unit/test_recording_throughput.py` guards an order-of-magnitude
  sustained-writer-rate floor at 5 % of target (operator-approved; measured
  over the best of several gated drains); `scripts/benchmark_recording.py`
  measures paced arrival on the target machine.
* `sqlite3.Connection.execute`/`executemany` are the only statement seams the
  fault-injection tests hook (a subclass of `sqlite3.Connection` injected via the
  store's `connection_factory`); the writer bulk-inserts via `executemany`, so
  a seam that hooks only `execute` misses the sample path.

## Qt stability: the PySide6 pin

* **PySide6 6.12.0 aborts the interpreter** (`none_dealloc: deallocating None`) after a few
  hundred `QTreeWidgetItem` rows are created, populated and discarded — a Shiboken/QVariant
  refcount regression, not application logic. 6.11.3 survives 100 000 items.
* The project pins **`PySide6==6.11.3`**; `tests/integration/test_pyside_stability.py`
  runs the same churn in a subprocess, so an upgrade fails a test instead of crashing the
  GUI in production.

## Node management (`opcua/node_management.py`)

* `UaClient.add_nodes(items: list[ua.AddNodesItem]) -> list[ua.AddNodesResult]` and
  `UaClient.delete_nodes(params: ua.DeleteNodesParameters) -> list[ua.StatusCode]`. There is **no**
  `Client.add_nodes`/`Client.delete_nodes`; the calls go through `client.uaclient`.
* `ua.AddNodesItem` fields: `ParentNodeId`, `ReferenceTypeId`, `RequestedNewNodeId`, `BrowseName`,
  `NodeClass`, `NodeAttributes`, `TypeDefinition`. `ua.AddNodesResult.AddedNodeId` is the NodeId the
  server assigned.
* **Leave `TypeDefinition` at its default.** Assigning `None` breaks request encoding
  (`AttributeError: 'NoneType' object has no attribute 'NodeIdType'`); an unset field serialises as
  a null NodeId.
* A `RequestedNewNodeId` with a **null identifier** (`ua.NodeId(0, namespace_index)`) asks asyncua's
  server to generate an id in that namespace — the project's only way of choosing an id.
* `ua.DeleteNodesParameters.NodesToDelete` is a list of **`ua.DeleteNodesItem`** (`NodeId`,
  `DeleteTargetReferences`), not of NodeIds; the `DeleteTargetReferences` flag lives on the item.
* asyncua's server implements both services for `UserRole.Admin` **only** (`NodeManagementService`);
  any other role is answered with a **ServiceFault** `BadUserAccessDenied`, which surfaces as a
  raised `ua.UaStatusCodeError` rather than a per-node StatusCode.
* After a good delete, reading the node raises `BadNodeIdUnknown` — the project uses that as the
  verification.

## Metadata attribute writes (`write_service.prepare_attribute_write`)

* `Node.write_attribute(attr, ua.DataValue(ua.Variant(ua.LocalizedText(Text=..., Locale=...),
  ua.VariantType.LocalizedText)))` sends one `WriteRequest`; a Bad result raises `ua.UaStatusCodeError`.
* `Node.read_attribute(attr, indexrange=None, raise_on_bad_status=False)` is the read-back path: with
  `raise_on_bad_status=False` the StatusCode is returned instead of raised.
* **asyncua's server permits non-Value attribute writes for `UserRole.Admin` only**
  (`asyncua/server/address_space.py::AttributeService.write`: any other role gets
  `BadUserAccessDenied` for `AttributeId != Value`). The demo server's users are `UserRole.User`, so
  metadata writes are refused there by design; a test that wants the positive path must start its own
  server with an Admin user manager.
* `ua.LocalizedText(Text, Locale)` — text first; passing `None` as the first argument sets `Text = None`.
* Writing `BrowseName`/`DisplayName` also renames the server-side reference descriptions — a client
  should not assume the old name survives anywhere in the address space.

## Interactive write and method call (`write_service`)

* `Node.write_value(ua.DataValue(ua.Variant(value, variant_type)))` sends one `WriteRequest`; a Bad
  result raises `ua.UaStatusCodeError` whose `.code` can be turned into a StatusCode name. Reading the
  previous value uses `Node.read_data_value()` (StatusCode + Variant + timestamps).
* `ObjectNode.call_method(method_node, *args)` returns the method result. **asyncua unwraps a single
  output argument** (a plain value, not a list) while multi-output methods return a list; the caller
  must normalise both (the project stores `CallOutcome.output_values`).
* `read_input_arguments()` returns `uaprotocol_auto.Argument` objects (not `ua.Argument`) with `Name`,
  `DataType`, `ValueRank` and `Description` (`LocalizedText` with `Text` first in its constructor).
* `Node.get_child(["InputArguments"])` raises when the property is absent — a method without arguments
  — so an empty signature is a normal result, not an error.
* A Good service result is not proof of effect: the project always reads the value back and compares
  it, and reports a differing read-back as a failure.

## Guarded write and method call (`write_service`)

* `Node.read_data_type()` returns a `ua.NodeId` whose `NodeIdType` is **not** necessarily `Numeric`:
  built-in DataTypes such as `Double` (`i=11`) come back as `NodeIdType.TwoByte`. Compare
  `NamespaceIndex == 0` and `isinstance(identifier, int)`, never the NodeIdType.
* `ua.datatype_to_varianttype(node_id)` accepts a `NodeId`, uses `int_type.Identifier` and returns
  `VariantType` for identifiers ≤ 25, `VariantTypeCustom` above that. Use it to pass an explicit
  variant type to `write_value` instead of letting `ua.Variant` infer (a Python `int` becomes `Int64`).
* `Node.write_value(ua.DataValue(ua.Variant(value, variant_type)))` raises `ua.UaStatusCodeError` on
  rejection (`BadNotWritable`, `BadTypeMismatch`, `BadUserAccessDenied`, …); the code is `exc.code`,
  not `exc.args[0]`.
* `Node.read_attribute(ua.AttributeIds.ValueRank)` returns the raw `Int32` **ValueRank**: `Temperature`
  reports `-1`, while the array variable `Samples` reports **`0`**, because asyncua's `add_variable`
  never sets the attribute. Per OPC UA Part 3 `0` means "one or more dimensions", so `0` and `1` are a
  one-dimensional array, `-1` is a scalar, and the ambiguous `-2`/`-3` must be decided from the entered
  text. Matrices (`>1`) are refused instead of being flattened.
* A decoded `InputArguments` value contains **`asyncua.ua.uaprotocol_auto.Argument`** objects, while
  `ua.Argument` is the hand-written `uaprotocol_hand.Argument` class — `isinstance(value[0], ua.Argument)`
  is `False`. Duck-type on `Name`/`DataType`/`ValueRank` instead.
* `object_node.call_method(method, *args)` expects a **Node** (or NodeId), not the NodeId *string*;
  passing a string yields `BadNoMatch` from the server.
* The server passes method arguments to the Python implementation as `ua.Variant` objects, so a
  demo/test implementation must unwrap `variant.Value` before using the value.
* `Node.read_attribute(ua.AttributeIds.UserAccessLevel)` / `Executable` return `DataValue`s whose
  `StatusCode` must be checked before trusting `Value.Value`.

## Device files (OPC UA Part 20 `FileType`, `opcua/file_transfer.py`)

* `ua.ObjectIds.FileType` is `i=11575`; the standard method ids exist (`FileType_Open`,
  `FileType_Read`, `FileType_Write`, `FileType_Close`, `FileType_GetPosition`,
  `FileType_SetPosition`) — but an **instance** gets its own method NodeIds, so the client resolves
  `Open`/`Read`/`Write`/`Close` from the object's components by BrowseName (namespace 0) and never
  assumes the standard ids.
* `ua.OpenFileMode` is an `IntEnum`: `Read=1`, `Write=2`, `EraseExisting=4`, `Append=8`. A write that
  should not leave the old tail behind opens with `Write | EraseExisting` (6).
* Method signatures (Part 20): `Open(Mode: Byte) -> FileHandle: UInt32`; `Close(FileHandle: UInt32)`;
  `Read(FileHandle: UInt32, Length: Int32) -> Data: ByteString`; `Write(FileHandle: UInt32,
  Data: ByteString)`; `GetPosition(FileHandle) -> UInt64`; `SetPosition(FileHandle, Position: UInt64)`.
  `Size` is **UInt64** and `OpenCount` is **UInt16** — writing a plain Python `int` into either is
  encoded as `Int64` and refused with `BadTypeMismatch` (the demo server writes them as
  `ua.Variant(value, VariantType.UInt64/UInt16)`).
* `Node.call_method` returns the raw `OutputArguments`: `None` for no output, **the `ua.Variant`
  itself** for one output, a list for several — so a single output must be unwrapped with `.Value`.
* `call_method(parent, methodid, *args)` accepts `ua.Variant` arguments as they are; plain Python
  values are converted by inference, which is why `write_service.prepare_call` builds
  `ua.Variant(value, declared_variant_type)` (`PreparedCall.variants`) and `send_prepared_call` sends
  those.
* Server side (demo/tests only): instantiating `FileType` with `add_object(..., objecttype=ua.ObjectIds.FileType)`
  creates the mandatory children (all six methods plus `Size`/`Writable`/`UserWritable`/`OpenCount`/`MimeType`/…)
  **without** callbacks, with NodeIds derived from the parent (`ns=2;s=DeviceConfig.Open`) and
  BrowseNames in namespace 0; `Server.link_method(node, callback)` binds a Python callback afterwards.
  `add_method` on the same object fails with `BadNodeIdExists` because instantiation already created
  those children.

## Sections to add with their phases

The following capabilities are **not implemented yet** and have no verified API here;
each must be verified against the installed package (and recorded in this document)
before it is coded: the guarded headless CLIs (Phase 5) reuse the guarded service
methods verified above and add no new asyncua surface. `history_service`'s HistoryUpdate
and `write_service`'s write/call/attribute/condition send paths, `node_management`'s
AddNodes/DeleteNodes and `file_transfer`'s FileType transfers are implemented, unit-tested
and reachable through the `client_service` guarded façade.
