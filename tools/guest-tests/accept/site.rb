#!/usr/bin/ruby
require 'socket'
require 'timeout'
require 'digest'
require 'json'
base=__dir__
page=File.binread(base+'/stress.html')
raise 'fixture hash mismatch' unless Digest::SHA256.hexdigest(page)=='869685f73c72d0b125e321406ba958d67b159ae1977e1ffbb093adbcf9e4aff5'
$stdout.sync=true
watchers=[]
pending=[]
stopped=false
server=TCPServer.new('127.0.0.1',18937)
puts 'YUDI_SAFARI150_LOOPBACK_READY'
deadline=Process.clock_gettime(Process::CLOCK_MONOTONIC)+2100
while (remaining=deadline-Process.clock_gettime(Process::CLOCK_MONOTONIC))>0
  # Safari may preconnect without sending a request. Do not block metrics
  # or a stop request behind an idle socket. Bound speculative connections.
  ready=IO.select([server]+pending,nil,nil,remaining)
  break unless ready
  readable=ready.first
  if readable.delete(server)
    pending << server.accept
    pending.shift.close if pending.length > 16
  end
  socket=readable.find { |s| pending.delete(s) }
  next unless socket
  begin
    Timeout.timeout(4) do
      method,target=socket.gets(2048).to_s.split(' ',3)
      headers={}
      while (line=socket.gets(2048)) && line!="\r\n"
        key,value=line.split(':',2)
        headers[key.downcase]=value.strip if value
      end
      path=target.to_s.split('?',2)[0]
      status=200
      body=''
      if method=='GET' && path=='/stress.html'
        body=page+%q{<script>
fetch('/watch-stop',{cache:'no-store'}).then(r=>r.text()).then(t=>{
 if(t==='stop') window.__YUDI_STRESS__.stop()
}).catch(()=>{});
</script>}
      elsif method=='GET' && path=='/watch-stop'
        if stopped
          body='stop'
        else
          raise "too many outstanding observers" if watchers.size >= 8
          watchers << socket.dup
          STDERR.puts 'YUDI_STOP_ARMED'
          next
        end
      elsif method=='POST' && path=='/stop-run'
        stopped=true
        watchers.each do |s|
          begin
            s.write("HTTP/1.1 200 OK\r\nContent-Length: 4\r\nConnection: close\r\n\r\nstop")
          rescue SystemCallError, IOError
          ensure
            s.close
          end
        end
        watchers.clear
        status=204
      elsif method=='GET' && path=='/health'
        body='YUDI_SAFARI150_LOOPBACK_OK'
      elsif method=='POST' && path=='/metrics'
        length=headers.fetch('content-length','0').to_i
        raise 'bad metrics size' unless length>0 && length<=8192
        data=socket.read(length)
        value=JSON.parse(data)
        raise 'bad metrics version' unless value.is_a?(Hash) && value['version']==1
        raise 'unexpected workload' unless [90,240].include?(value['duration']) &&
          value['intensity']==150 && value['seed']==20261202
        event=value.fetch('event')
        raise 'bad event' unless %w[start phase sample visibility finish context-lost].include?(event)
        state=value.fetch('state')
        raise 'bad state' unless state.is_a?(String) && state.match?(/\A[a-z_-]{1,32}\z/)
        gl=value.fetch('gl').to_s.gsub(/[^A-Za-z0-9._-]/,'_')[0,48]
        w,h=value.fetch('viewport')
        nums=[value.fetch('elapsed_s'),value.fetch('frames'),value.fetch('gl_frames'),
              value.fetch('errors'),value.fetch('hidden_s'),value.fetch('max_ms'),w,h]
        raise 'bad counters' unless nums.all? { |x| x.is_a?(Numeric) && x>=0 && x.finite? }
        STDERR.puts ['YD_MET',value['duration'],event,state,*nums[0,3],gl,*nums[3..-1]].join(' ')
        status=204
      else
        status=404
      end
      socket.write("HTTP/1.1 #{status} OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: #{body.bytesize}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n#{body}")
    end
  rescue Timeout::Error, SystemCallError, JSON::ParserError, RuntimeError, KeyError, TypeError => error
    puts 'YUDI_SAFARI150_LOOPBACK_ERROR '+error.to_s
  ensure
    socket.close
  end
end
