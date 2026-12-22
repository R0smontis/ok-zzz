import 'dart:async';
import 'dart:convert';
import 'dart:io';

typedef Data = Map<String, dynamic>;
typedef Request = Future<Data> Function(Data message);

List<Data> rows(dynamic value) => (value as List? ?? const []).cast<Data>();

class Engine {
  Socket? _socket;
  late StreamIterator<String> _lines;
  Future<void> _tail = Future.value();

  Future<void> _connect() async {
    final env = Platform.environment;
    if (env['OKZZZ_UI_PORT'] == null || env['OKZZZ_UI_TOKEN'] == null) {
      throw const FormatException('请运行 ok-zzz.exe 打开应用');
    }
    final socket = await Socket.connect(
      InternetAddress.loopbackIPv4,
      int.parse(env['OKZZZ_UI_PORT']!),
      timeout: const Duration(seconds: 4),
    );
    socket.setOption(SocketOption.tcpNoDelay, true);
    _socket = socket;
    _lines = StreamIterator(
      socket
          .cast<List<int>>()
          .transform(utf8.decoder)
          .transform(const LineSplitter()),
    );
    socket.writeln(env['OKZZZ_UI_TOKEN']);
  }

  Future<Data> request(Data msg) {
    final result = _tail.then((_) async {
      if (_socket == null) await _connect();
      _socket!.writeln(jsonEncode(msg));
      if (!await _lines.moveNext()) throw const SocketException('引擎已退出');
      final response = jsonDecode(_lines.current) as Data;
      if (response['error'] != null) throw FormatException(response['error']);
      return response['value'] as Data;
    });
    _tail = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }
}
