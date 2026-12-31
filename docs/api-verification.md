# Verified library facts

Everything below was read from the installed packages (`asyncua 2.1.0`,
`PySide6 6.11.3`, `cryptography 50.0.2`, Python 3.11) and is exercised by the test
suite. A fact that is not here is not a fact this project may rely on.

Environment: `Python 3.11.2 · asyncua 2.1.0 · PySide6 6.11.3 · uv`.

## Client construction and lifecycle (Phase 1)

| API | Verified behaviour |
|---|---|
| `Client(url, timeout=…, auto_reconnect=…, reconnect_max_delay=…, reconnect_request_timeout=…)` | Constructs without connecting; `auto_reconnect` needs the other two to bound retries. |
| `client.session` | **Does not exist.** The session is `client.uaclient.session`. |
| `client.set_user(name)` / `client.set_password(value)` | Username identity; the password is sent as configured. |
| `client.load_client_certificate(path)` / `client.load_private_key(path, password)` | Coroutines; used only for certificate identity. |
| `await client.set_security(policy, cert, key, key_password, server_certificate, mode)` | Coroutine. Passing `server_certificate=None` silently fetches the server certificate, so the approved DER bytes are always passed explicitly. |
| `await client.connect()` / `await client.disconnect()` | Connect is bounded by the caller with `asyncio.wait_for`; disconnect is called from `safe_disconnect()`. |
| `client.get_namespace_array()` | Returns the namespace array; a failure is reported as an empty table, never a crash. |

## Discovery without a session (Phase 1)

| API | Verified behaviour |
|---|---|
| `client.connect_socket()` → `send_hello()` → `open_secure_channel()` → `get_endpoints()` | Channel-level GetEndpoints; no identity and no session. |
| `close_secure_channel()` / `disconnect_socket()` | Must be called in `finally`; `_fetch_endpoints` does. |
| `ua.EndpointDescription.ServerCertificate` | Bytes of the certificate that endpoint presented; SHA-256 of them is the fingerprint shown for approval. |
| `ua.EndpointDescription.SecurityMode` | `ua.MessageSecurityMode` enum; `None_` renders as `None`. |

## Security policies

| API | Verified behaviour |
|---|---|
| `asyncua.crypto.security_policies` classes | The real names are `SecurityPolicyNone`, `SecurityPolicyBasic128Rsa15`, `SecurityPolicyBasic256`, `SecurityPolicyBasic256Sha256`, `SecurityPolicyAes128Sha256RsaOaep`, `SecurityPolicyAes256Sha256RsaPss`. The `SecurityPolicy` prefix is part of the name. |
| `.URI` | Class attribute; each class has a stable URI. |
| ECC | No `SecurityPolicyEcc*` class exists; `PART6_ECC_POLICIES` is reporting only and every ECC request is refused with a reason. |

## Browse (Phase 1)

| API | Verified behaviour |
|---|---|
| `session.browse(ua.BrowseParameters)` | Returns one `ua.BrowseResult` per `BrowseDescription`. |
| `BrowseParameters.View.Timestamp` | Must be set (the epoch value is used) or the server may refuse the view. |
| `BrowseParameters.RequestedMaxReferencesPerNode` | Bounds one response; the remainder comes back as `ContinuationPoint`. |
| `session.browse_next(ua.BrowseNextParameters)` | `ReleaseContinuationPoints=True` releases; it is called in `finally`, including after cancellation. |
| `ua.ReferenceDescription` | `NodeId`, `BrowseName` (`QualifiedName`), `DisplayName` (`LocalizedText`), `NodeClass`, `ReferenceTypeId`. |
| Duplicate children | A server may return the same NodeId through two reference types; the model keeps one row and merges the reference type names. |

## Attribute reads (Phase 1)

| API | Verified behaviour |
|---|---|
| `session.read(ua.ReadParameters)` | Returns `ua.DataValue` per `ReadValueId`; it does **not** raise on a bad StatusCode, so every status is inspected. |
| `DataValue.Value` | A `ua.Variant`; the payload is `.Value`. |
| `DataValue.SourceTimestamp` / `ServerTimestamp` | Present when the read asked for timestamps (`TimestampsToReturn.Both`). |
| Unreadable attribute | Returns the attribute's own StatusCode (for example `BadAttributeIdInvalid` on Value of an Object); the inspector marks it instead of showing an empty value. |
| `ValueRank` | `-1` is a scalar, `0` means "one or more dimensions", `1` is one dimension. `Add_variable` in the demo server leaves `0` on an array variable. |

## Batched attribute reads (Phase 2)

| API | Verified behaviour |
|---|---|
| `session.read(ua.ReadParameters)` with many `ReadValueId` | Results come back in request order, one `ua.DataValue` per requested attribute; the reply length is checked against `len(nodes) × len(attributes)` and a short reply raises instead of producing an incomplete snapshot. |
| Chunking | A request of 100 nodes × 7–9 attributes is answered in full by the demo server. 100 nodes per chunk is the configured bound (`defaults.DEFAULT_READ_ATTRIBUTE_CHUNK_NODES`). |
| Per-attribute status | An Object answers `BadAttributeIdInvalid` for Value/AccessLevel/UserAccessLevel; each refused attribute is recorded on the node (`unavailable`) instead of aborting the node. |
| `TimestampsToReturn.Both` | Needed for the Value timestamps; structural attributes simply carry no timestamps. |
| ValueRank `0` | The demo `Samples` array reports `0`; the inspector and the export both render that as "one or more dimensions". |

## Server status (Phase 2)

| API | Verified behaviour |
|---|---|
| `i=2259` ServerStatus/State | `Int32`; `ua.ServerState(0).name` is `Running` on the demo. |
| `i=2267` ServiceLevel | `Byte`; the demo answers `255`. |
| `i=2994` Auditing | The demo answers **Good with a Null variant**; the snapshot records it as "not stated by the server", never as `False`. |
| `i=2992`/`i=2993` SecondsTillShutdown/ShutdownReason | Good + Null on the demo; also "not stated". |
| `i=2258`/`i=2257` CurrentTime/StartTime | `DateTime` values; ordering is asserted by the test. |
| `i=2262…2266` BuildInfo | ProductUri, ManufacturerName, SoftwareVersion, BuildNumber (String), BuildDate (DateTime). |
| `i=2255`/`i=2254` NamespaceArray/ServerArray | Arrays; the snapshot keeps counts only. |
| `i=11704` OperationLimits and children | `MaxNodesPerRead` 11705, `MaxNodesPerWrite` 11707, `MaxNodesPerMethodCall` 11709, `MaxNodesPerBrowse` 11710, `MaxNodesPerTranslateBrowsePathsToNodeIds` 11712, `MaxNodesPerNodeManagement` 11713, `MaxMonitoredItemsPerCall` 11714. A limit the server does not state is listed with `value=None` and a non-Good status. |
| Reading shape | Values are read once with `TimestampsToReturn.Neither`; the per-node StatusCode decides whether a field is a fact. |

## Live subscriptions

| API | Verified behaviour |
|---|---|
| `Client.create_subscription(period_ms, handler)` | **A coroutine**; the publishing interval is milliseconds as a float, and the handler is any object with `datachange_notification`/`status_change_notification`/`event_notification`. |
| `Subscription.subscribe_data_change(nodes, queuesize=…, sampling_interval=…)` | Coroutine; returns one entry per node — an integer server handle for an accepted item, or a `ua.StatusCode` for a refused one (a single node yields a bare value, not a list). |
| Handler payload | `datachange_notification(node, value, data)`; the DataValue (status, source and server timestamp) is `data.monitored_item.Value`, and `node.nodeid` is the monitored NodeId. |
| `Subscription.unsubscribe(handles)` / `Subscription.delete()` | Both coroutines. `delete()` alone can leave items behind, so stop unsubscribes the accepted handles first and deletes the subscription afterwards. |
| `Subscription` lifetime | One subscription per session is enough for every node: a second `subscribe_data_change` call on a live subscription adds items instead of creating a second subscription. |

## Live events

| API | Verified behaviour |
|---|---|
| `Subscription.subscribe_events(sourcenode, evtypes=BaseEventType, evfilter=None, queuesize=0)` | Coroutine returning **one** integer handle. With no filter it builds one from the event type; for `BaseEventType` it also drops the WhereClause. |
| Event object | The handler receives an `asyncua.common.events.Event` whose **attributes are named after the selected browse paths** — `EventType`, `SourceNode`, `SourceName`, `Time`, `ReceiveTime`, `Severity`, `Message`, `EventId` — and a nested field keeps its path, e.g. `AckedState/Id`. `vars(event)` also holds `server_handle`/`select_clauses`/`event_fields`/`data_types`/`emitting_node`, which are not fields. |
| Default filter breadth | The auto-built filter also selects the condition fields (`ConditionClassId`, `ConditionSubClassId`, …) even for a plain `BaseEventType` subscription; the client must therefore report them as *not stated*, not as empty strings. |
| Non-notifier node | Subscribing to a node without the `SubscribeToEvents` bit is **refused by the server** and asyncua raises `UaStatusCodeError` (`BadServiceUnsupported` against the demo server); the item is not silently accepted. |
| Server side | `Server.get_event_generator(etype=None, emitting_node=ObjectIds.Server)` is a coroutine that sets `SubscribeToEvents` on the emitting node; `generator.event.Severity = …` then `await generator.trigger(message=…)` sends one event. Without that generator the demo Server object has no notifier bit. |

## Condition state

| API | Verified behaviour |
|---|---|
| Component layout | `AckedState`, `ConfirmedState` and `EnabledState` are hierarchical components whose Boolean **`Id`** property carries the state; `Retain` is a Boolean property of the condition itself. Browsing with `HierarchicalReferences` (`i=33`, subtypes included) returns components and properties together, so one browse per node finds all four. |
| Browse-name matching | A demo node created with `add_object(nodeid, "DemoAlarm")` gets a **namespace-0 BrowseName** (`DemoAlarm`, not `2:DemoAlarm`); matching must therefore use the name part, never the qualified text. |
| Reading | The `Id` values and `Retain` are read in one batched `Read` (`read_value_payloads`); a Null or non-Boolean answer is *not exposed*/*wrong type*, never coerced to `False`. |
| Missing component | A browsed node without the component simply has no such child; this is evidence of absence and is reported as *not exposed*, not as `False`. |
| Unknown node | Browsing a NodeId the server does not know raises (`BadNodeIdUnknown`) rather than returning an empty child list, so the reader surfaces a `BrowseError`. |

## History reads

| API | Verified behaviour |
|---|---|
| Entry point | `Client` has **no** `history_read` in 2.1.0; `UaClient.history_read(params)` exists and delegates to `Session.history_read(params)`, which takes one `HistoryReadParameters` and returns one `HistoryReadResult` **per node** in the request. |
| `HistoryReadParameters` | `HistoryReadDetails` is typed as `ExtensionObject` but accepts the typed `ReadRawModifiedDetails` directly. `ReleaseContinuationPoints` defaults to **`True`**, so a normal read must set it to `False` or the server treats it as a release request. `TimestampsToReturn` defaults to `Source`; use `Both` to keep the server timestamp too. |
| Result shape | `HistoryReadResult.StatusCode`, `.ContinuationPoint` (bytes) and `.HistoryData` converted back to `HistoryData` with `DataValues` (each a `ua.DataValue` with `Value`, `StatusCode`, `SourceTimestamp`, `ServerTimestamp`). |
| `NumValuesPerNode` clipping | The asyncua demo server **clips at `NumValuesPerNode` without returning a continuation point**, so a result that reaches the requested bound cannot be called complete: report it as bounded/unknown. |
| Empty answer | For a node without history (and even for an unknown NodeId) the demo server answers `Good` with an empty `HistoryData` and only logs a warning server-side. An empty list is therefore evidence of "nothing in this request", never of "no history exists". |
| Ordering | An unbounded read (`StartTime` = `EndTime` = win epoch, i.e. no bounds) returns the stored values **newest first**; a bounded window returns them oldest first. The client keeps the server order and does not re-sort. |
| Server-side storage | `Server.historize_node_data_change(node)` stores through a **10 ms publish subscription**, so several writes inside one publish interval are coalesced into fewer stored values. `HistoryManager.set_storage(...)` accepts any `HistoryStorageInterface`; the demo replaces it with a storage that takes its own seed values and then ignores subscription writes, which is the only way to get a timing-independent series. `HistoryStorageInterface.save_node_value` requires the node to be registered first (`new_historized_node`), and a storage-level registration is idempotent only if the subclass makes it so — `HistoryDict.new_historized_node` raises for a node it already knows. |
| Timestamps on write | A `DataValue` written with a `SourceTimestamp` older than the value currently on the node can be stored with the server's own "now" instead (seen on the first seeded write), so a test must not assume the timestamp it supplied was kept. |

## Functional checks

| Fact | Verified behaviour |
|---|---|
| `i=2259` ServerStatus.State | Readable as a Value; the demo answers the enumeration value `0` (`Running`). Reported as the raw value, never mapped to an invented label. |
| `i=2255` NamespaceArray | Readable as an array of namespace URIs; the demo array contains `http://opcfoundation.org/UA/`, `urn:freeopcua:python:server` and `urn:opcua-workbench:demo`, which is how a check can address a demo variable by namespace *index*. |
| `i=85` Objects | Browsable with the shared bounded browse (6 children on the demo) and its BrowseName reads as `Objects`. |
| Disconnected session | With no client, every check is *skipped*; nothing is guessed and nothing is marked as failed. |

## Demo server (tests only)

| API | Verified behaviour |
|---|---|
| `Server(user_manager=…)` | The user manager is a **constructor** argument; there is no `set_user_manager()` method. |
| `await server.register_namespace(uri)` | **A coroutine.** Awaiting is required; without it the returned namespace index is a coroutine and every NodeId creation fails. |
| `Node.add_variable(nodeid, bname, val, varianttype=None, datatype=None)` | `val` is the third positional argument. |
| `Node.add_property(nodeid, bname, val, varianttype=None, datatype=None)` | Same shape; pass the plain value plus `varianttype`. |
| `UserManager.get_user(iserver, username=None, password=None, certificate=None)` | Returns a `User` or `None`. The demo returns `UserRole.Admin` for the authenticated demo username (node management needs Admin) and `UserRole.User` for anonymous. |
| `User` / `UserRole` | Import from `asyncua.server.user_managers`, not from `asyncua.server.users`. |
| INFO logging | Loading the standard address space logs thousands of INFO lines; the demo CLI defaults to WARNING so a caller's pipe cannot fill and block startup. |

## Qt stability

| API | Verified behaviour |
|---|---|
| PySide6 6.11.3 | The verified pin. 6.12.0 aborts the process (`none_dealloc: deallocating None`) after a few thousand `QTreeWidgetItem` operations (reproduced in the sibling Explorer project). |
| `QAbstractItemModel` churn | 300 rounds × 50 child rows survive in a subprocess; `tests/integration/test_pyside_stability.py` fails instead of aborting pytest. |
| `QTreeView.expand()` | Does **not** reliably call `fetchMore()`; the page asks the model itself from the `expanded` signal. |
| Shutdown | `window.close()`, `deleteLater()` and `processEvents()` before interpreter exit; without it PySide6 can abort during finalisation. |

## Writes (Phase 5)

| API | Verified behaviour |
|---|---|
| `UaSession.read(params)` / `UaSession.write(params)` | **Coroutines** (`inspect.iscoroutinefunction` is true for both); `read` returns one `ua.DataValue` per `ReadValueId` and does not raise on a bad StatusCode, `write` returns one `ua.StatusCode` per value. |
| `ua.WriteParameters` | The only field is `NodesToWrite` (a list of `ua.WriteValue`). |
| `ua.WriteValue` | Fields `NodeId`, `AttributeId`, `IndexRange`, `Value` (`ua.DataValue`), `data_type`. A value write is `AttributeId = ua.AttributeIds.Value` (13). |
| `ua.DataValue(ua.Variant(...))` | `DataValue.Value` is the `ua.Variant`; its payload is `.Value.Value` and its type is `.Value.VariantType`. |
| `ua.Variant(payload, ua.VariantType(id), is_array=True)` | `VariantType` values equal the Part 6 built-in type ids (Boolean 1 … Double 11, String 12, DateTime 13, Guid 14, ByteString 15), so `ua.VariantType(data_type_id)` names the type of a DataType attribute. |
| `ua.VariantType(1234)` | Raises `ValueError` for an id that is not a built-in type; a custom DataType must not be coerced. |
| DataType attribute | Reads back a **`ua.NodeId`**, not an integer: `ns=0;i=11` for Double. A DataType in another namespace is an enumeration or structure, not a built-in. |
| `ua.StatusCode.name` / `.is_good()` | Render `BadUserAccessDenied`, `Good`, … and decide success; a write's StatusCode is per value. |
| `ua.NodeId.fromstring` | **Does not exist** (the method is `ua.NodeId.from_string`); the project always parses through `node_reader.parse_node_id`. |
| `asyncio.TimeoutError` | Is the builtin `TimeoutError` on Python 3.11, so one `except TimeoutError` covers both. |

## Access levels and server-side writes (demo server only)

| API | Verified behaviour |
|---|---|
| `ua.AccessLevel` | An enum of bit **indices** (`CurrentRead = 0`, `CurrentWrite = 1`, `HistoryRead = 2`, …), not of masks: `CurrentRead | CurrentWrite` is `1`, which still means read-only. The mask is `(1 << CurrentRead) | (1 << CurrentWrite)` = 3. |
| `Node.add_variable(...)` | Publishes a variable with `AccessLevel = UserAccessLevel = 1` (read-only); it has no `access_level` parameter. |
| `await server.iserver.aspace.write_attribute_value(nodeid, attr, DataValue)` | Sets a server-owned attribute such as `AccessLevel`/`UserAccessLevel`; a client-style `node.write_attribute(...)` on the server's own node is refused. This is a **demo-server** tool, never part of the client. |
| `AddressSpace._call` → method callback | The callback is invoked as `callback(parent_nodeid, *InputArguments)` where each argument is the **`ua.Variant`** from the request (unwrap `.Value`), it may be a coroutine, and it returns a list of `ua.Variant`, a `ua.CallMethodResult` or a `ua.StatusCode`. Any exception inside it is logged and returned as `BadUnexpectedError` — the client sees only that status. |

## Method calls (Phase 5)

| API | Verified behaviour |
|---|---|
| `UaSession.call(requests: list[ua.CallMethodRequest])` | **Coroutine taking a list** and returning one `ua.CallMethodResult` per request; it does not raise for a refused method, so every StatusCode is inspected. |
| `ua.CallMethodRequest` | Fields `ObjectId`, `MethodId`, `InputArguments`. The serializer requires **`ua.Variant` items**: a plain python value raises `AttributeError: 'float' object has no attribute 'VariantType'` inside `variant_to_binary`. |
| `ua.CallMethodResult` | Fields `StatusCode`, `InputArgumentResults` (per-argument StatusCodes), `OutputArguments` (a list of `ua.Variant`), `InputArgumentDiagnosticInfos`. |
| `ua.Argument` | Fields `Name`, `DataType` (a `ua.NodeId`), `ValueRank`, `ArrayDimensions`, `Description`; this is what a method publishes in its `InputArguments` property. **Two classes exist**: `ua.Argument` (`uaprotocol_hand`) and the decoded `uaprotocol_auto.Argument`; `isinstance` against either silently drops what the server sent, so the reader is duck-typed. |
| `InputArguments` property | Resolved by browsing the **method** node and matching BrowseName `InputArguments` (the browse name carries no namespace prefix in the result). A method without it publishes no argument list (it is not "zero typed arguments" by inference). |

## Metadata writes (Phase 5)

| API | Verified behaviour |
|---|---|
| Attribute ids | `ua.AttributeIds.Description` (5), `DisplayName` (4), `BrowseName` (3). |
| `ua.WriteValue` for metadata | Setting `AttributeId` and a `DataValue` of `ua.LocalizedText` (Description/DisplayName, `ua.VariantType.LocalizedText`) or `ua.QualifiedName` (BrowseName, `ua.VariantType.QualifiedName`) is accepted by the asyncua server for an Admin user, and the new value reads back. |
| Non-Value writes and roles | For a non-Admin user (`UserRole.User`), `AttributeService.write` returns per-item `BadUserAccessDenied` for every attribute other than `Value`; this is a per-item StatusCode, not a service fault. Anonymous cannot change metadata on the demo server. |
| `write_attribute_value` side effect | Writing `BrowseName` or `DisplayName` also syncs the name snapshot in existing `ReferenceDescription`s, so a browse after the write shows the new name. The demo `Line1` object was created with `BrowseName` namespace 0 even though its NodeId is `ns=2;s=Line1`; an unqualified new BrowseName keeps the current namespace. |

## Node management (Phase 5)

| API | Verified behaviour |
|---|---|
| `UaSession.add_nodes(items: list[ua.AddNodesItem])` | Coroutine taking a **list** and returning one `ua.AddNodesResult` per item (`StatusCode`, `AddedNodeId`). One item is sent per request. |
| `UaSession.delete_nodes(params: ua.DeleteNodesParameters)` | Coroutine taking `DeleteNodesParameters(NodesToDelete=[ua.DeleteNodesItem])` and returning one `ua.StatusCode` per item. `DeleteNodesItem` fields: `NodeId`, `DeleteTargetReferences`. |
| `ua.AddNodesItem` | Fields `ParentNodeId`, `ReferenceTypeId`, `RequestedNewNodeId`, `BrowseName`, `NodeClass`, `NodeAttributes`, `TypeDefinition`. `ObjectAttributes`/`VariableAttributes` default `SpecifiedAttributes` already include `DisplayName`, `Description`, `DataType`, `ValueRank`, `Value`, `AccessLevel`; setting fields works and the demo server reads them back. |
| `ua.NodeId()` | The null NodeId (`TwoByte 0`), `has_null_identifier() == True`. Against asyncua 2.1.0 an empty `RequestedNewNodeId` is generated in **namespace 0** (observed `ns=0;i=20001`), so this build requires an explicit requested NodeId instead of relying on server assignment. |
| `ua.QualifiedName` | Constructor order is `QualifiedName(Name, NamespaceIndex)`; `QualifiedName.from_string("2:X")` exists. |
| Node management role | asyncua's `NodeManagementService` requires `User(role=UserRole.Admin)`; a non-admin add is answered with a **service fault** `BadUserAccessDenied`, which the client receives as `UaStatusCodeError` (not a per-item `AddNodesResult`). `UaStatusCode(exc.code).name` recovers the name. The demo username (`demo`/`demo-pass`) is Admin; anonymous stays User. |
| Duplicate / existing NodeId | Adding with an existing `RequestedNewNodeId` returns the per-item status `BadNodeIdExists`. asyncua's server duplicate BrowseName check covers `HasProperty` children, so this client's preview checks the parent's children itself and refuses a duplicate BrowseName before sending. |
| Deleting | `DeleteNodes` with `DeleteTargetReferences=true` removes references from other nodes to the deleted node. It does **not** cascade to children: a child added under a deleted parent remains readable. Deleting an unknown or already-deleted node returns `BadNodeIdUnknown`. |

## Device files (Phase 5)

| API | Verified behaviour |
|---|---|
| `ua.OpenFileMode` | An enum of **values**: `Read = 1`, `Write = 2`, `EraseExisting = 4`, `Append = 8`. A combined mode is the bitwise OR of those values (Write with EraseExisting = 6, Read = 1), taken with `int(mode.value)`. |
| `ua.ObjectIds.FileType` | `11575`; `FileType_Open = 11580`, `FileType_Read = 11585`, `FileType_Write = 11588`, `FileType_Close = 11583`. These are the **type's** method ids: an instance gets its own NodeIds, so a client resolves the methods from the object's own Method children by browse name. |
| asyncua FileType helper | `asyncua/client/ua_file_transfer.py` exists (the `UaFileTransfer` helper) but nothing instantiates `BaseFileType` on a server, so the demo builds a plain Object with `Open`/`Read`/`Write`/`Close` methods and asyncua's method callback shape. |
| `Node.add_method(nodeid, name, callback, inputs, outputs)` | Publishes an `InputArguments` property whose entries carry the declared `ua.VariantType` as `DataType` (`Byte`, `UInt32`, `Int32`, `ByteString`) and `ValueRank = -1`; the argument **names are empty**. The shared `prepare_call` therefore types each argument from the server's own declaration. |
| Callback arguments and results | The callback receives the request's `ua.Variant` arguments (unwrap `.Value`); returning `[ua.Variant(payload, ua.VariantType.X)]` answers the matching output arguments, and an empty list answers none. |
| Reading the delivered payload | `send_prepared_call` exposes `CallResult.outputs` as **display text** (truncated at 200 characters), so a `FileType` read takes the bytes from `CallResult.output_payloads`, which holds the plain server values unwrapped from `ua.Variant`. |
| ByteString arguments | The one write path types a `ByteString` from **hexadecimal** text (`bytes.fromhex`), so a file chunk is sent as `piece.hex()` and arrives at the server as the original bytes. |
| Read end-of-file | A `Read` that returns an empty `ByteString` is the end of the file; a `Read` may also return fewer bytes than requested without being the end, so the client loops until an empty answer or the cap. |
| Failure shape | A refused `FileType` method is a per-call `ua.CallMethodResult` with a Bad `StatusCode` (the `Call` service itself does not raise); a timeout surfaces as `TimeoutError`, which the shared call path reports as `outcome_unknown`. |

## Secure connections (Phase 5)

| API | Verified behaviour |
|---|---|
| `Server.load_certificate` / `Server.load_private_key` | Loading both makes the server advertise **all** secure policies of asyncua 2.1.0 — `Aes128_Sha256_RsaOaep`, `Aes256_Sha256_RsaPss`, `Basic256Sha256` in `Sign` and `SignAndEncrypt` — plus the `None` endpoints, all carrying the same server certificate DER. Without them the server advertises `None` only. |
| `uacrypto.load_private_key` / `load_certificate` | PEM versus DER is decided by the **file suffix**: `_is_pem_format` is `Path(path).suffix.lower() == ".pem"` (an explicit `format` argument overrides it). A PEM key named `server.key` is therefore read as DER and fails; name the key `*.pem`. |
| `EndpointDescription.ServerCertificate` | The discovery answer carries the server certificate as DER `ByteString` per endpoint. The client keeps those bytes as `EndpointInfo.certificate_der` (excluded from `to_dict` and `repr`) so the approval dialog can show the subject, issuer, serial, validity and SHA-256 the operator is asked to approve. |
| Client certificate + `server_certificate_der` | A client with a generated certificate and `*.pem` key, `server_certificate_der` set to the approved DER and `security_policy_uri`/`security_mode` of the advertised endpoint connects to `Basic256Sha256`/`SignAndEncrypt` and reads `ns=2;s=Temperature` = 21.5. |
| Certificate contents | asyncua logs warnings when the certificate carries no SAN hostname or application-URI entry but still connects; certificate chaining, revocation and trust are **not** validated by asyncua, so the one trust-store fingerprint decides as documented. |
| `cryptography` helpers | `x509.Certificate.not_valid_before_utc` / `not_valid_after_utc` are timezone-aware; `subject.rfc4514_string()` is the subject text; `serial_number` is an `int`. `ssl.DER_cert_to_PEM_cert` / `PEM_cert_to_DER_cert` convert without a parse of the trust decision. |

## Consequences for the design

1. Discovery gets its own short-lived client inside `client_factory.py`, closed in `finally`.
2. Browse and attribute reads live in `node_reader.py` and never use `get_children_descriptions`
   (it neither bounds the request nor releases continuation points).
3. A secure endpoint is only ever connected with explicitly approved DER bytes; there is no
   trust-on-first-use fetch.
4. The browser is a `QAbstractItemModel` with lazy loading, and expansion triggers the fetch
   explicitly.
5. The demo server awaits `register_namespace` and keeps its log level quiet by default.
6. A download uses the same bounded browse and a chunked Read, and records every cut; the exporter
   serialises the resulting snapshot without touching a server.
