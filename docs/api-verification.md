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

## Sections to add with their phases

The following capabilities are **not implemented yet** and have no verified API here;
each must be verified against the installed package (and recorded in this document)
before it is coded: subscriptions and data-change filters (Phase 3), events and stored
events (Phase 3), history read/update (Phase 3), server status/diagnostics (Phase 3),
NodeSet2 export and dependency collection (Phase 2), address-space comparison (Phase 2),
certificate chains and CRLs (Phase 5), guarded writes and method calls (Phase 5),
AddNodes/DeleteNodes (Phase 5), device files (Phase 5), sequences (Phase 5).
