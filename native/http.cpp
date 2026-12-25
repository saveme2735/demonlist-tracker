#include <windows.h>
#include <winhttp.h>
#include <memory>
#include <string>

namespace {
using Handle = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;

// Each worker owns a session and a connection. Responses live until its next GET.
struct Client {
    Handle session{nullptr, WinHttpCloseHandle};
    Handle connection{nullptr, WinHttpCloseHandle};
    std::string body;
};

struct Response {
    DWORD status;
    wchar_t retryAfter[64], reset[64], remaining[64];
    const char* data;
    size_t size;
};

void header(HINTERNET request, const wchar_t* name, wchar_t (&out)[64]) {
    DWORD length = sizeof(out);
    if (!WinHttpQueryHeaders(request, WINHTTP_QUERY_CUSTOM, name, out, &length, nullptr))
        out[0] = 0;
}
} // namespace

extern "C" __declspec(dllexport) DWORD open_client(const wchar_t* host, int timeout, Client** out) noexcept {
    try {
        auto client = std::make_unique<Client>();
        client->session.reset(WinHttpOpen(L"DemonlistTracker/1.0 (+https://github.com/saveme2735/demonlist-tracker)",
            WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, nullptr, nullptr, 0));
        auto session = client->session.get();
        if (!session || !WinHttpSetTimeouts(session, timeout, timeout, timeout, timeout))
            return GetLastError();
        client->connection.reset(WinHttpConnect(session, host, INTERNET_DEFAULT_HTTPS_PORT, 0));
        if (!client->connection) return GetLastError();
        *out = client.release();
        return ERROR_SUCCESS;
    } catch (...) {
        return ERROR_OUTOFMEMORY;
    }
}

extern "C" __declspec(dllexport) void close_client(Client* client) noexcept {
    delete client;
}

extern "C" __declspec(dllexport) DWORD get_json(Client* client, const wchar_t* path, Response* out) noexcept {
    try {
        const wchar_t* types[] = {L"application/json", nullptr};
        Handle request(WinHttpOpenRequest(client->connection.get(), L"GET", path, nullptr, nullptr,
                                          types, WINHTTP_FLAG_SECURE), WinHttpCloseHandle);
        auto h = request.get();
        DWORD decompress = WINHTTP_DECOMPRESSION_FLAG_GZIP | WINHTTP_DECOMPRESSION_FLAG_DEFLATE;
        DWORD disabled = WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_COOKIES;
        if (!h || !WinHttpSetOption(h, WINHTTP_OPTION_DECOMPRESSION, &decompress, sizeof(decompress)) ||
            !WinHttpSetOption(h, WINHTTP_OPTION_DISABLE_FEATURE, &disabled, sizeof(disabled)) ||
            !WinHttpSendRequest(h, nullptr, 0, nullptr, 0, 0, 0) || !WinHttpReceiveResponse(h, nullptr))
            return GetLastError();

        DWORD length = sizeof(out->status);
        if (!WinHttpQueryHeaders(h, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                 nullptr, &out->status, &length, nullptr))
            return GetLastError();
        header(h, L"Retry-After", out->retryAfter);
        header(h, L"RateLimit-Reset", out->reset);
        header(h, L"RateLimit-Remaining", out->remaining);
        client->body.clear();
        char buffer[32768];
        for (;;) {
            DWORD received = 0;
            if (!WinHttpReadData(h, buffer, sizeof(buffer), &received)) return GetLastError();
            if (!received) break;
            if (client->body.size() + received > 128 * 1024 * 1024) return ERROR_FILE_TOO_LARGE;
            client->body.append(buffer, received);
        }
        out->data = client->body.data();
        out->size = client->body.size();
        return ERROR_SUCCESS;
    } catch (...) {
        return ERROR_OUTOFMEMORY;
    }
}
