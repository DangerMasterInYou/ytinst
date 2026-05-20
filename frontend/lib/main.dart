import 'dart:convert';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:url_launcher/url_launcher.dart';

void main() {
  runApp(const MyApp());
}

class MyApp extends StatelessWidget {
  const MyApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'YouTube Audio Downloader',
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: Colors.deepPurple),
        useMaterial3: true,
      ),
      home: const DownloadPage(),
    );
  }
}

class DownloadPage extends StatefulWidget {
  const DownloadPage({super.key});

  @override
  State<DownloadPage> createState() => _DownloadPageState();
}

class _DownloadPageState extends State<DownloadPage> {
  final TextEditingController _urlController = TextEditingController();
  final List<Map<String, dynamic>> _results = [];
  bool _isLoading = false;

  static const String _baseUrl = 'http://localhost:8000';

  Future<void> _startDownload() async {
    final rawText = _urlController.text.trim();
    if (rawText.isEmpty) return;

    final urls = rawText
        .split(RegExp(r'[\s,]+'))
        .where((s) => s.isNotEmpty)
        .toList();

    if (urls.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Введите хотя бы одну ссылку')),
      );
      return;
    }

    setState(() {
      _isLoading = true;
      _results.clear();
    });

    try {
      final response = await http.post(
        Uri.parse('$_baseUrl/download'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'urls': urls, 'type': 'audio'}),
      );

      if (response.statusCode == 200) {
        final List<dynamic> data = jsonDecode(response.body);
        setState(() {
          _results.addAll(data.cast<Map<String, dynamic>>());
        });
      } else {
        final error = jsonDecode(response.body)['detail'] ?? 'Ошибка сервера';
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Ошибка: $error')));
      }
    } catch (e) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Сетевая ошибка: $e')));
    } finally {
      setState(() {
        _isLoading = false;
      });
    }
  }

  Future<void> _downloadFile(Map<String, dynamic> item) async {
    final downloadId = item['download_id'] as String?;
    if (downloadId == null) return;

    final url = '$_baseUrl/download/$downloadId';

    try {
      final uri = Uri.parse(url);
      if (await canLaunchUrl(uri)) {
        await launchUrl(uri, mode: LaunchMode.externalApplication);
      } else {
        throw Exception('Не удалось открыть ссылку для скачивания');
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Ошибка скачивания: $e')));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('YouTube Audio Downloader'),
        backgroundColor: Theme.of(context).colorScheme.inversePrimary,
      ),
      body: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          children: [
            TextField(
              controller: _urlController,
              maxLines: 5,
              decoration: const InputDecoration(
                hintText:
                    'Вставьте ссылки (по одной на строку или через запятую)',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 16),
            ElevatedButton(
              onPressed: _isLoading ? null : _startDownload,
              child: _isLoading
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Text('Скачать аудио'),
            ),
            const SizedBox(height: 24),
            Expanded(
              child: _results.isEmpty
                  ? const Center(
                      child: Text('Здесь появятся результаты загрузки'),
                    )
                  : ListView.builder(
                      itemCount: _results.length,
                      itemBuilder: (context, index) {
                        final item = _results[index];
                        final isError = item['error'] != null;
                        final hasDownload = item['download_id'] != null;

                        return Card(
                          color: isError
                              ? Colors.red.shade50
                              : Colors.green.shade50,
                          child: ListTile(
                            leading: Icon(
                              isError ? Icons.error : Icons.check_circle,
                              color: isError ? Colors.red : Colors.green,
                            ),
                            title: Text(item['title'] ?? item['url'] ?? ''),
                            subtitle: Text(
                              isError
                                  ? 'Ошибка: ${item['error']}'
                                  : '${item['filename']} (${item['file_size_mb']} MB)',
                            ),
                            trailing: hasDownload
                                ? IconButton(
                                    icon: const Icon(Icons.download),
                                    onPressed: () => _downloadFile(item),
                                  )
                                : null,
                          ),
                        );
                      },
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
